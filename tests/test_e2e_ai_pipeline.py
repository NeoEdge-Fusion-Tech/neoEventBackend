import os
import sys
import time
import requests
import urllib.request
import django
from django.core.files.uploadedfile import SimpleUploadedFile

# Add backend directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
django.setup()

from accounts.models import User, BiometricIdentity
from events.models import Event
from tickets.models import EventRegistration
from photos.models.photo import Photo, UserPhoto
from accounts.tasks import process_biometric_image
from photos.tasks import extract_faces_from_photos

def download_image(url, filename):
    if not os.path.exists(filename):
        print(f"Downloading {filename}...")
        urllib.request.urlretrieve(url, filename)
    return filename

def run_e2e_test():
    print("=== Starting E2E AI Pipeline Test ===")
    
    # 1. Download sample face images
    selfie_path = download_image("https://raw.githubusercontent.com/deepinsight/insightface/master/sample-images/t1.jpg", "test_selfie.jpg")
    group_photo_path = download_image("https://raw.githubusercontent.com/deepinsight/insightface/master/sample-images/t1.jpg", "test_group.jpg")
    
    # 2. Setup Database Mocks
    user_email = "test_ai_attendee@example.com"
    owner_email = "test_ai_owner@example.com"
    
    # Cleanup previous runs
    User.objects.filter(email=user_email).delete()
    User.objects.filter(email=owner_email).delete()
    Event.objects.filter(title="AI Test Event").delete()

    print("Creating Test Users and Event...")
    attendee = User.objects.create_user(
        email=user_email, username="test_ai_attendee", password="password123", role="ATTENDEE"
    )
    
    owner = User.objects.create_user(
        email=owner_email, username="test_ai_owner", password="password123", role="OWNER"
    )

    event = Event.objects.create(
        title="AI Test Event",
        description="Testing AI Pipeline",
        owner=owner
    )
    
    attendee_profile = attendee.attendee_profile
    
    registration = EventRegistration.objects.create(
        event=event,
        attendee=attendee_profile,
        attendee_email=user_email,
        ai_consent=True,
    )

    # 3. Upload Selfie and Trigger Scan
    print("Uploading Selfie and triggering Attendee Scan...")
    with open(selfie_path, 'rb') as f:
        selfie_data = f.read()
    
    attendee.reference_image.save('selfie.jpg', SimpleUploadedFile('selfie.jpg', selfie_data))
    attendee.save()

    BiometricIdentity.objects.get_or_create(email=user_email, defaults={"user": attendee})
    process_biometric_image(user_email, attendee.reference_image.url, user_id=str(attendee.id))

    # 4. Upload Event Photo
    print("Uploading Event Photo...")
    with open(group_photo_path, 'rb') as f:
        group_photo_data = f.read()

    photo = Photo.objects.create(
        event=event,
        uploader=owner,
        media_file=SimpleUploadedFile('group.jpg', group_photo_data)
    )

    # 5. Trigger Photo Embedding Generation
    print("Triggering Photo Embedding Task...")
    extract_faces_from_photos([str(photo.id)])

    # Give Celery/FastAPI some time to process if it's asynchronous
    print("Waiting for AI processing (5 seconds)...")
    time.sleep(5)

    # 6. Validate Results
    print("Validating Matches in DB...")
    user_photos = UserPhoto.objects.filter(user=attendee, event=event)
    
    if user_photos.exists():
        print(f"SUCCESS: Found {user_photos.count()} matches for the Attendee!")
        for up in user_photos:
            print(f" - Matched Photo ID: {up.photo.id}, Confidence: {up.confidence_score}")
    else:
        print("FAILED: No matches found for the Attendee in the uploaded event photos.")
        print("Checking Photo ai_status...")
        photo.refresh_from_db()
        print(f"Photo AI Status: {photo.ai_status}")

    print("=== Test Complete ===")

if __name__ == "__main__":
    run_e2e_test()
