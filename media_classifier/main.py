import hmac
import logging
import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, BackgroundTasks, Depends, Header, HTTPException, status
from sqlalchemy import text

from .database import SessionLocal
from .schemas import MatchUserEventRequest, ProcessBatchRequest, ProcessReferenceRequest
from .service import (
    get_face_app,
    match_user_against_existing_event_photos,
    process_and_map_photo,
    process_reference_image,
)

logger = logging.getLogger(__name__)


def verify_internal_api_key(x_internal_api_key: str | None = Header(default=None)):
    expected = os.getenv("AI_INTERNAL_API_KEY", "").strip()
    if expected:
        if not x_internal_api_key or not hmac.compare_digest(x_internal_api_key, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing internal API key.",
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        get_face_app()
    except Exception as exc:
        logger.error("Failed to warm up InsightFace model at startup: %s", exc, exc_info=True)
    yield


app = FastAPI(title="Face Recognition & Mapping Service (SQLAlchemy)", lifespan=lifespan)


def process_batch(photos: list, event_id: str, consented_user_ids: list | None = None):
    db = SessionLocal()
    try:
        for photo_item in photos:
            process_and_map_photo(photo_item.id, photo_item.url, event_id, db, consented_user_ids)
    except Exception as e:
        logger.exception("Batch processing failed for event %s: %s", event_id, e)
    finally:
        db.close()


def process_reference(email: str, image_url: str, user_id: str | None = None):
    db = SessionLocal()
    try:
        process_reference_image(email, image_url, db, user_id)
    except Exception as e:
        logger.exception("Reference processing failed for %s: %s", email, e)
    finally:
        db.close()


def match_user_event(user_id: str, event_id: str):
    db = SessionLocal()
    try:
        match_user_against_existing_event_photos(user_id, [event_id], db)
    except Exception as e:
        logger.exception("Retroactive match failed for user %s event %s: %s", user_id, event_id, e)
    finally:
        db.close()


@app.get("/healthz", tags=["Health"])
async def healthz():
    return {"status": "ok"}


@app.get("/readyz", tags=["Health"])
async def readyz():
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database not ready: {exc}")
    finally:
        db.close()
    return {"status": "ready"}


@app.post(
    "/process-batch",
    tags=["AI Processing"],
    summary="Process a batch of event photos",
    description="Reads a batch of photos from storage, extracts 512D facial vectors using InsightFace, and executes pgvector similarity queries to map faces to consented attendees.",
    dependencies=[Depends(verify_internal_api_key)],
)
async def process_batch_endpoint(
    request: ProcessBatchRequest,
    background_tasks: BackgroundTasks,
):
    background_tasks.add_task(process_batch, request.photos, request.event_id, request.consented_user_ids)
    return {"status": "batch_processing_started", "photos_queued": len(request.photos)}


@app.post(
    "/process-reference",
    tags=["AI Processing"],
    summary="Generate 512D Vector for Attendee Reference Image",
    description="Extracts the facial embeddings from a user's uploaded selfie and stores it in the BiometricIdentity table for future event matching.",
    dependencies=[Depends(verify_internal_api_key)],
)
async def process_reference_endpoint(
    request: ProcessReferenceRequest,
    background_tasks: BackgroundTasks,
):
    background_tasks.add_task(process_reference, request.email, request.image_url, request.user_id)
    return {"status": "reference_processing_started"}


@app.post(
    "/match-user-event",
    tags=["AI Processing"],
    summary="Retroactively Match Consented User Against Existing Event Photos",
    description="Matches an attendee's stored 512D face embedding against already-extracted PhotoFace vectors for a specific event.",
    dependencies=[Depends(verify_internal_api_key)],
)
async def match_user_event_endpoint(
    request: MatchUserEventRequest,
    background_tasks: BackgroundTasks,
):
    background_tasks.add_task(match_user_event, request.user_id, request.event_id)
    return {"status": "retroactive_matching_started"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8002)
