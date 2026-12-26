import ipaddress
import logging
import os
import socket
import threading
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

import cv2
import numpy as np
from insightface.app import FaceAnalysis
from sqlalchemy import delete, select, text, update

from .models import PhotoModel, PhotoFaceModel, BiometricIdentityModel, UserPhotoModel

logger = logging.getLogger(__name__)

# We assume this script runs inside media_classifier, so media folder is at ../media/
MEDIA_ROOT = os.path.realpath(
    os.getenv("MEDIA_ROOT", os.path.join(os.path.dirname(os.path.dirname(__file__)), "media"))
)
ALLOWED_MEDIA_HOSTS = {
    h.strip().lower()
    for h in os.getenv("ALLOWED_MEDIA_HOSTS", "").split(",")
    if h.strip()
}
MAX_IMAGE_BYTES = int(os.getenv("MAX_IMAGE_BYTES", str(25 * 1024 * 1024)))  # 25 MB cap

ENV = os.getenv("ENV", "local")
IS_LOCAL = ENV == "local"
LOCAL_S3_ENDPOINT_URL = os.getenv("LOCAL_S3_ENDPOINT_URL", "").rstrip("/")
LOCAL_S3_PUBLIC_URL = os.getenv("LOCAL_S3_PUBLIC_URL", "").rstrip("/")
_LOCAL_S3_ALLOWED_HOSTS = {
    urllib.parse.urlparse(u).hostname.lower()
    for u in (LOCAL_S3_ENDPOINT_URL, LOCAL_S3_PUBLIC_URL)
    if u and urllib.parse.urlparse(u).hostname
}

_face_app = None
_face_app_lock = threading.Lock()


def get_face_app() -> FaceAnalysis:
    """Lazy-initialize InsightFace once (thread-safe) with safe CPU fallback."""
    global _face_app
    if _face_app is None:
        with _face_app_lock:
            if _face_app is None:
                model_name = os.getenv("INSIGHTFACE_MODEL_NAME", "buffalo_l")
                app = FaceAnalysis(name=model_name)
                ctx_id = int(os.getenv("INSIGHTFACE_CTX_ID", "0"))
                try:
                    app.prepare(ctx_id=ctx_id, det_size=(640, 640))
                except Exception:
                    logger.warning("InsightFace prepare failed with ctx_id=%s; falling back to CPU (-1)", ctx_id)
                    app.prepare(ctx_id=-1, det_size=(640, 640))
                _face_app = app
    return _face_app


def _rewrite_local_s3_url(image_url: str) -> str:
    """In ENV=local Docker, rewrite public MinIO URL (localhost:9000) to internal endpoint (minio:9000)."""
    if IS_LOCAL and LOCAL_S3_PUBLIC_URL and LOCAL_S3_ENDPOINT_URL:
        if image_url.startswith(LOCAL_S3_PUBLIC_URL + "/") or image_url == LOCAL_S3_PUBLIC_URL:
            return LOCAL_S3_ENDPOINT_URL + image_url[len(LOCAL_S3_PUBLIC_URL):]
    return image_url


def _validate_remote_url(image_url: str) -> None:
    """Prevent SSRF by allowing only public http/https URLs (plus configured local MinIO in ENV=local)."""
    parsed = urllib.parse.urlparse(image_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Unsupported URL scheme or missing host: {image_url}")

    hostname = parsed.hostname.lower()

    # Explicitly allow the configured local S3/MinIO endpoint when running ENV=local
    if IS_LOCAL and LOCAL_S3_ENDPOINT_URL:
        local_parsed = urllib.parse.urlparse(LOCAL_S3_ENDPOINT_URL)
        local_port = local_parsed.port or (443 if local_parsed.scheme == "https" else 80)
        req_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if hostname == (local_parsed.hostname or "").lower() and req_port == local_port:
            return

    if ALLOWED_MEDIA_HOSTS and hostname not in ALLOWED_MEDIA_HOSTS:
        raise ValueError(f"Host '{hostname}' is not in ALLOWED_MEDIA_HOSTS")

    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve host '{hostname}': {exc}") from exc

    for _, _, _, _, sockaddr in addr_infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(f"Blocked non-public IP address ({ip}) for URL: {image_url}")


def read_image_from_disk(file_path: str):
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Image not found at {file_path}")
    img = cv2.imread(file_path, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Could not decode image at {file_path}")
    return img


def _encode_url_path(url: str) -> str:
    """Percent-encode spaces and non-ASCII characters in the URL path without double-encoding."""
    parsed = urllib.parse.urlsplit(url)
    encoded_path = urllib.parse.quote(parsed.path, safe="/%:@!$&'()*+,;=-._~")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, encoded_path, parsed.query, parsed.fragment))


def read_image_from_url(image_url: str):
    fetch_url = _encode_url_path(_rewrite_local_s3_url(image_url))
    _validate_remote_url(fetch_url)
    try:
        req = urllib.request.Request(fetch_url, headers={"User-Agent": "NeoEvent-AI/1.0"})
        with urllib.request.urlopen(req, timeout=15) as response:
            raw_bytes = response.read(MAX_IMAGE_BYTES + 1)
            if len(raw_bytes) > MAX_IMAGE_BYTES:
                raise ValueError(f"Image exceeds max allowed size ({MAX_IMAGE_BYTES} bytes)")
        arr = np.asarray(bytearray(raw_bytes), dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError(f"Could not decode image at {fetch_url}")
        return img
    except Exception as e:
        raise ValueError(f"Failed to fetch or decode image from {fetch_url}: {e}") from e


def _is_remote_url(url: str) -> bool:
    if not (url.startswith("http://") or url.startswith("https://")):
        return False
    for local_prefix in ("http://localhost:8000/media/", "http://127.0.0.1:8000/media/"):
        if url.startswith(local_prefix):
            return False
    return True


def _resolve_local_media_path(url: str) -> str:
    clean_url = url
    for local_prefix in ("http://localhost:8000/media/", "http://127.0.0.1:8000/media/"):
        if clean_url.startswith(local_prefix):
            clean_url = clean_url[len(local_prefix):]
            break
    if clean_url.startswith("/media/"):
        clean_url = clean_url.replace("/media/", "", 1)
    elif clean_url.startswith("media/"):
        clean_url = clean_url.replace("media/", "", 1)
    clean_url = clean_url.lstrip("/")

    candidate = os.path.realpath(os.path.join(MEDIA_ROOT, clean_url))
    if os.path.commonpath([MEDIA_ROOT, candidate]) != MEDIA_ROOT:
        raise ValueError(f"Blocked path traversal attempt: {url}")
    return candidate


def _parse_uuids(raw_ids: list | None) -> list[uuid.UUID]:
    if not raw_ids:
        return []
    parsed: list[uuid.UUID] = []
    for raw in raw_ids:
        try:
            parsed.append(uuid.UUID(str(raw)))
        except (ValueError, TypeError):
            logger.warning("Skipping invalid consented user UUID: %s", raw)
    return parsed


def _upsert_biometric_record(
    db,
    email: str,
    user_uuid: uuid.UUID | None,
    status_val: str,
    status_message: str,
    embedding=None,
    clear_encoding: bool = False,
):
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    existing_identity = db.execute(
        select(BiometricIdentityModel).where(BiometricIdentityModel.email == email)
    ).scalar_one_or_none()

    if existing_identity:
        values_to_update = {
            "status": status_val,
            "status_message": status_message,
            "last_updated": now_utc,
        }
        if embedding is not None:
            values_to_update["face_encoding"] = embedding
        elif clear_encoding:
            values_to_update["face_encoding"] = None
        if user_uuid:
            values_to_update["user_id"] = user_uuid
        db.execute(
            update(BiometricIdentityModel)
            .where(BiometricIdentityModel.email == email)
            .values(**values_to_update)
        )
    else:
        db.add(
            BiometricIdentityModel(
                email=email,
                user_id=user_uuid,
                face_encoding=embedding if not clear_encoding else None,
                status=status_val,
                status_message=status_message,
                last_updated=now_utc,
            )
        )


def match_user_against_existing_event_photos(user_id: str, event_ids: list[str], db) -> int:
    """
    Retroactively matches a single consented user's BiometricIdentity against already-extracted
    PhotoFace embeddings for the given event_ids.
    """
    if not user_id or not event_ids:
        return 0

    user_uuid = uuid.UUID(str(user_id))
    event_uuids = _parse_uuids(event_ids)
    if not event_uuids:
        return 0

    identity = db.execute(
        select(BiometricIdentityModel)
        .where(BiometricIdentityModel.user_id == user_uuid)
        .where(BiometricIdentityModel.face_encoding.isnot(None))
    ).scalar_one_or_none()

    if not identity or identity.face_encoding is None:
        logger.info("No active face encoding for user %s; skipping retroactive match.", user_id)
        return 0

    threshold = float(os.getenv("FACE_MATCH_COSINE_THRESHOLD", "0.6"))
    distance_expr = PhotoFaceModel.face_embedding.cosine_distance(identity.face_encoding)

    rows = db.execute(
        select(
            PhotoFaceModel.photo_id,
            PhotoModel.event_id,
            distance_expr.label("distance"),
        )
        .join(PhotoModel, PhotoFaceModel.photo_id == PhotoModel.id)
        .where(PhotoModel.event_id.in_(event_uuids))
        .where(PhotoFaceModel.face_embedding.isnot(None))
        .where(distance_expr < threshold)
        .order_by(distance_expr)
    ).all()

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    matched_photo_ids: set[uuid.UUID] = set()
    created_count = 0

    for photo_uuid, event_uuid, distance in rows:
        if photo_uuid in matched_photo_ids:
            continue
        matched_photo_ids.add(photo_uuid)

        existing = db.execute(
            select(UserPhotoModel)
            .where(UserPhotoModel.user_id == user_uuid)
            .where(UserPhotoModel.photo_id == photo_uuid)
        ).scalar_one_or_none()

        if not existing:
            similarity_score = round(max(0.0, min(1.0, 1.0 - float(distance))), 4)
            db.add(
                UserPhotoModel(
                    id=uuid.uuid4(),
                    user_id=user_uuid,
                    photo_id=photo_uuid,
                    event_id=event_uuid,
                    confidence_score=similarity_score,
                    source="AI",
                    created_at=now_utc,
                    updated_at=now_utc,
                )
            )
            created_count += 1

    if matched_photo_ids:
        db.execute(
            update(PhotoModel)
            .where(PhotoModel.id.in_(list(matched_photo_ids)))
            .values(ai_status="MAPPED_TO_USERS")
        )

    db.commit()
    logger.info(
        "Retroactive match for user %s across %d event(s): %d new photo(s) mapped.",
        user_id,
        len(event_uuids),
        created_count,
    )
    return created_count


def process_reference_image(email: str, image_url: str, db, user_id: str = None):
    """
    Extracts 512D embedding from a user's reference selfie, updates BiometricIdentity status,
    and retroactively matches against existing photos of events where the user has ai_consent=True.
    """
    user_uuid = None
    try:
        if not user_id:
            row = db.execute(
                text("SELECT id FROM accounts_user WHERE email = :email LIMIT 1"),
                {"email": email},
            ).fetchone()
            if row:
                user_id = str(row[0])
        user_uuid = uuid.UUID(str(user_id)) if user_id else None

        if _is_remote_url(image_url):
            img = read_image_from_url(image_url)
        else:
            media_path = _resolve_local_media_path(image_url)
            img = read_image_from_disk(media_path)

        faces = get_face_app().get(img)
        if len(faces) == 0:
            logger.info("No face detected in reference image for %s", email)
            _upsert_biometric_record(
                db,
                email=email,
                user_uuid=user_uuid,
                status_val="NO_FACE",
                status_message="No clear face detected. Please upload a well-lit, front-facing selfie.",
                clear_encoding=True,
            )
            db.commit()
            return

        embedding = faces[0].embedding

        _upsert_biometric_record(
            db,
            email=email,
            user_uuid=user_uuid,
            status_val="READY",
            status_message="Face profile active and ready for event photo matching.",
            embedding=embedding,
        )
        db.commit()
        logger.info("Successfully updated biometric encoding for %s", email)

        # Retroactively match against already-uploaded photos of consented events
        if user_uuid:
            consented_rows = db.execute(
                text(
                    """
                    SELECT DISTINCT er.event_id
                    FROM tickets_eventregistration er
                    INNER JOIN accounts_attendeeprofile ap ON er.attendee_id = ap.id
                    WHERE ap.user_id = :user_id
                      AND er.ai_consent = TRUE
                    """
                ),
                {"user_id": str(user_uuid)},
            ).fetchall()
            consented_event_ids = [str(r[0]) for r in consented_rows if r[0]]
            if consented_event_ids:
                match_user_against_existing_event_photos(str(user_uuid), consented_event_ids, db)

    except Exception as e:
        logger.exception("Error processing reference image for %s: %s", email, e)
        db.rollback()
        try:
            _upsert_biometric_record(
                db,
                email=email,
                user_uuid=user_uuid,
                status_val="FAILED",
                status_message="Could not process reference photo. Please try a different image.",
            )
            db.commit()
        except Exception:
            db.rollback()


def process_and_map_photo(photo_id: str, media_url: str, event_id: str, db, consented_user_ids: list = None):
    """
    Processes a single event photo and maps detected faces strictly to consented attendees.
    """
    try:
        photo_uuid = uuid.UUID(str(photo_id))
        event_uuid = uuid.UUID(str(event_id))

        if _is_remote_url(media_url):
            img = read_image_from_url(media_url)
        else:
            media_path = _resolve_local_media_path(media_url)
            img = read_image_from_disk(media_path)

        faces = get_face_app().get(img)
        if len(faces) == 0:
            db.execute(update(PhotoModel).where(PhotoModel.id == photo_uuid).values(ai_status="NO_FACES"))
            db.commit()
            return

        # Idempotent re-processing: clear prior extracted faces for this photo before inserting
        db.execute(delete(PhotoFaceModel).where(PhotoFaceModel.photo_id == photo_uuid))

        consented_uuids = _parse_uuids(consented_user_ids)
        threshold = float(os.getenv("FACE_MATCH_COSINE_THRESHOLD", "0.6"))
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        mapped_any = False

        for face in faces:
            bbox = face.bbox.astype(int).tolist()
            embedding = face.embedding
            det_score = round(float(getattr(face, "det_score", 0.0)), 4)

            db.add(
                PhotoFaceModel(
                    id=uuid.uuid4(),
                    photo_id=photo_uuid,
                    face_embedding=embedding,
                    bounding_box=bbox,
                    confidence=det_score,
                    created_at=now_utc,
                    updated_at=now_utc,
                )
            )

            # Privacy gate: NEVER match against the global user table when 0 attendees consented
            if not consented_uuids:
                continue

            distance_expr = BiometricIdentityModel.face_encoding.cosine_distance(embedding)
            closest_row = db.execute(
                select(BiometricIdentityModel.user_id, distance_expr.label("distance"))
                .where(BiometricIdentityModel.user_id.isnot(None))
                .where(BiometricIdentityModel.face_encoding.isnot(None))
                .where(BiometricIdentityModel.user_id.in_(consented_uuids))
                .where(distance_expr < threshold)
                .order_by(distance_expr)
                .limit(1)
            ).first()

            if closest_row:
                matched_user_id, distance = closest_row
                similarity_score = round(max(0.0, min(1.0, 1.0 - float(distance))), 4)

                existing_user_photo = db.execute(
                    select(UserPhotoModel)
                    .where(UserPhotoModel.user_id == matched_user_id)
                    .where(UserPhotoModel.photo_id == photo_uuid)
                ).scalar_one_or_none()

                if not existing_user_photo:
                    db.add(
                        UserPhotoModel(
                            id=uuid.uuid4(),
                            user_id=matched_user_id,
                            photo_id=photo_uuid,
                            event_id=event_uuid,
                            confidence_score=similarity_score,
                            source="AI",
                            created_at=now_utc,
                            updated_at=now_utc,
                        )
                    )
                mapped_any = True

        new_status = "MAPPED_TO_USERS" if mapped_any else "FACES_DETECTED"
        db.execute(update(PhotoModel).where(PhotoModel.id == photo_uuid).values(ai_status=new_status))
        db.commit()

    except Exception as e:
        logger.exception("Failed to process photo %s: %s", photo_id, e)
        db.rollback()
        try:
            db.execute(
                update(PhotoModel).where(PhotoModel.id == uuid.UUID(str(photo_id))).values(ai_status="FAILED")
            )
            db.commit()
        except Exception:
            db.rollback()
