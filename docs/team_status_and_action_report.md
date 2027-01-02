# NeoEvent — Product Status, Innovations & Pre-Launch Action Report

**Prepared for:** NeoEvent Engineering & Product Team  
**Date:** January 2, 2027  
**Active Branches:**
* **Backend (`neoEventBackend`):** `feat/platform-innovations` (pushed to `origin`)
* **Frontend (`neoEventUsers`):** `feat/platform-innovations` (pushed to `origin`) & `feat/landing-page-redesign` (local, ready for review/commit)
* **Mobile Validator (`mobile-validator`):** `main` (`9c5dbda`, 1 local fix commit)

---

## 1. Executive Summary

NeoEvent now delivers an end-to-end event lifecycle uniting **Event Owners**, **Creative Vendors (Photographers, Videographers, DJs, Planners, Caterers)**, **Gate Validators**, and **Attendees** around AI-powered facial photo delivery (`InsightFace buffalo_l` + PostgreSQL `pgvector`).

This report documents:
1. All **implemented innovative & core features** ready for QA/demo.
2. **Planned innovations** deferred to the next development phase.
3. **Audited bugs, privacy gaps, and workflow improvements** required before full production launch.

---

## 2. Implemented Features (Ready for Team Review)

### A. Innovative Market-Differentiating Features
1. **Live Event Photo Wall & Venue QR Kiosk**
   * **API:** `GET /api/photos/events/<uuid:event_id>/live-wall/` (`backend/photos/views/photo.py`)
   * **UI:** `/events/:eventId/live-wall` (`frontend/src/pages/LivePhotoWall.jsx`), launched from **Organizer Event Details → Gallery → Live Wall**.
   * **Highlights:** Full-screen projector/TV cinema mode with **Spotlight** (Ken Burns smooth zoom + filmstrip) and **Mosaic** views, 8-second live polling with `Just Uploaded` badges, fullscreen toggle, and a **Venue QR Kiosk** panel with scannable QR code and live photo/match counters. Private events require owner auth or `?token=<share_token>`.
2. **Branded Share Cards & Instant Social Stories**
   * **UI:** `frontend/src/components/ShareCardModal.jsx` (integrated into `PhotoGallery.jsx` and `EventConsole.jsx`).
   * **Highlights:** 100% client-side HTML5 Canvas export in **Story (9:16 — 1080×1920)** and **Post (4:5 — 1080×1350)** formats across 3 themes (**Midnight Gold**, **Cinematic Bleed**, **Editorial Ivory**), with toggleable event branding, photographer credit, NeoEvent badge, PNG download, and native Web Share API support.
3. **Searchable Vendor Marketplace & 1-Click Event Invite**
   * **API:** `GET /api/vendors/marketplace/` (`backend/vendors/views.py`) with `?q=`, `?subtype=`, `?location=`, `?min_rating=`, `?sort=`, dynamic facets, SQL-annotated ratings, and portfolio previews.
   * **UI:** `/vendors` (`frontend/src/pages/VendorMarketplace.jsx`), linked via **Creatives** in `Navbar.jsx`, including a 1-click **Invite to Event** modal for logged-in Event Owners.
4. **Smart Organizer Analytics & AI Match Pulse**
   * **API:** `GET /api/events/<uuid:id>/analytics/` (`backend/events/views/event_setup.py`, owner/admin only).
   * **UI:** **Analytics** tab (`frontend/src/pages/organizer/AnalyticsTab.jsx`) in `OrganizerEventDetails.jsx`.
   * **Highlights:** SVG progress rings (**Check-In Rate**, **Capacity Fill**, **AI Match Coverage**, **Avg AI Confidence**), segmented AI photo pipeline bar, `Opted In → Matched → Emailed` funnel, daily registration velocity chart, ticket tier breakdown, photographer leaderboard, and 1-click **Export CSV Report**.
5. **Redesigned High-Engagement Landing Page** *(branch `feat/landing-page-redesign`)*
   * **UI:** `frontend/src/pages/Home.jsx` & `frontend/src/components/Footer.jsx`.
   * **Highlights:** Clear value-prop hero, dual-input pill search (`keyword + city`), quick-intent chips, 3 editorial pillar cards (**Events**, **Creatives**, **AI Memories**), live **Featured Creatives** strip, 3-step **How AI Photo Delivery Works** bento with privacy badge, split Host/Creative CTA banner, and a 4-column footer.

### B. Core Platform & AI Pipeline Hardening
* **InsightFace `buffalo_l` Upgrade:** ResNet-50 ArcFace (`w600k_r50.onnx`) + RetinaFace (`det_10g.onnx`), calibrated `FACE_MATCH_COSINE_THRESHOLD=0.6`, URL percent-encoding for filenames with spaces, and `max_length=500` on `Photo` URL fields.
* **Private Events & Shareable Invite Links:** `Event.share_token` (`events/0021`), `?invite=` validation across event detail/tickets/registration, and 1-click **Reset Invite Link**.
* **Event Archiving & Guarded Permanent Delete:** `Event.is_archived` (`events/0022`). Deleting an event with photos or registrations archives it by default (preserving attendee **My Memories** albums & payment records); empty drafts or explicit `?force=true` (typing the event title) hard-delete. Includes `POST /api/events/<id>/restore/`.
* **Guest Account Claim:** Shadow accounts created during guest registration can claim their account via OTP verification (`/signup/attendee?claim=1&next=...`), preserving their original registration selfie and matched photos.
* **Biometric Vault & Privacy Controls:** Live status (`NOT_SET`, `PROCESSING`, `READY`, `NO_FACE`, `FAILED`), retroactive matching (`POST /match-user-event`), post-registration `PATCH /api/attendee/registrations/<id>/ai-consent/`, **Right to be Forgotten** (`DELETE /api/profile/biometrics/`), 15-minute presigned GET URLs for S3/MinIO reference selfies, `transaction.on_commit()` task dispatch, and `UserPhoto.notified_at` deduplication to prevent repeat gallery-ready emails.
* **Attendee Experience:** Per-event Bento photo albums (`GET /api/photos/my-albums/`), editorial 3-column Masonry / Grid gallery with floating selection dock & keyboard lightbox, and streamlined logged-in event registration (auto-locked account email + automatic reuse of saved Biometric Vault selfie).

---

## 3. Planned Innovative Features (Yet to Be Implemented)

| # | Feature | Product & Market Value | Existing Building Blocks |
|---|---|---|---|
| **1** | **Photo Monetization (Watermarked Preview → Paid High-Res Unlock)** | Unlocks a second revenue stream on free-ticket events (weddings, graduations, galas, marathons). Attendees see AI-matched watermarked previews for free and pay via Paystack to unlock full-res originals. | Pillow watermarking (`events/tasks.py`), dual `Photo.media_file` / `raw_media_file`, HMAC-verified Paystack integration (`payments/`). |
| **2** | **Browser-Based QR Gate Scanner (`/validator/scanner`)** | Eliminates mobile app install friction for volunteer ushers and organizers—any authorized phone browser becomes a live check-in & badge-printing station. | `POST /api/tickets/validator/checkin/`, `GET /api/tickets/validator/search/`, `GET /api/tickets/badge/<code>/`. |
| **3** | **Claim Ticket by Registration Code (Cross-Email Matching)** | Lets a logged-in attendee link a ticket registered under a different email (using their `registration_code`), immediately unlocking their Event Console and triggering retroactive AI matching. | `EventRegistration.registration_code`, `POST /match-user-event`. |

---

## 4. Audited Issues & Pre-Launch Fixes Required

### Priority 0 (Must Fix Before Public Launch)

1. **Vendor Invitations Auto-Accept Instead of Requiring Vendor Approval**
   * **Root Cause:** `backend/events/serializers/vendor_invite.py` (line 77) hardcodes `is_confirmed=True` in `VendorInviteSerializer.create()`. Although `POST /api/events/invitations/<code>/respond/` (`VendorRespondToInviteView`) and `vendorService.respondToInvite()` already exist, invites skip the pending state and `VendorDashboard.jsx` has no **Accept / Reject** UI.
   * **Required Fix:**
     * Change `VendorInviteSerializer.create()` to set `is_confirmed=False` (and optionally add an explicit `status` field: `PENDING`, `ACCEPTED`, `DECLINED`).
     * Send an email notification to the vendor upon invitation with a link to their dashboard.
     * Update `VendorDashboard.jsx` (**Event Assignments**) to separate **Pending Invitations** (with **Accept** and **Decline** buttons calling `vendorService.respondToInvite`) from **Confirmed Assignments**, and block media uploads until `is_confirmed=True`.
     * Update `VendorsTab.jsx` on the organizer dashboard to clearly show `Pending` / `Confirmed` / `Declined` badges.

2. **Live Event Photo Wall Needs Explicit Attendee Public-Display Consent**
   * **Root Cause:** Currently `EventRegistration.ai_consent` only authorizes *private* AI facial matching into the attendee's personal vault. Displaying an attendee's face publicly on a venue **Live Event Photo Wall** (`GET /api/photos/events/<id>/live-wall/`) is a distinct privacy consent that is not yet requested during registration.
   * **Required Fix:**
     * Add `live_wall_consent = models.BooleanField(default=False)` to `EventRegistration` (with migration).
     * Add a clear, separate opt-in checkbox on `Registration.jsx` (and toggle in `EventConsole.jsx`): *"I consent to event photos featuring me being displayed on the venue Live Photo Wall."*
     * Update `LivePhotoWallView` to exclude any photo linked via `UserPhoto` to an attendee who has `live_wall_consent=False` (and provide an organizer toggle for strict consent-only wall mode vs. public-highlights mode).

### Priority 1 (Security & Production Readiness)

3. **Scope Validators to Assigned Events**
   * **Root Cause:** `backend/events/views/validator.py` (`ValidatorEventListView`) and `backend/tickets/views/validator_checkin.py` (`ValidatorCheckInView`, `ValidatorAttendeeSearchView`) allow any authenticated `VALIDATOR` user to view and check in attendees across *all* active events on the platform rather than only events they are assigned to.
   * **Required Fix:** Add an `EventValidator` (or `assigned_events` M2M on `ValidatorProfile`) and filter all validator endpoints to assigned events only.

4. **Enforce Private S3/MinIO Prefix Policy on `attendee_references/`**
   * **Status:** Django serializers already generate 15-minute presigned GET URLs for `reference_image`.
   * **Required Fix:** In production AWS S3 (and local MinIO bucket policy), explicitly deny anonymous `s3:GetObject` on `media/attendee_references/*` while keeping `events/*` readable as needed.

5. **Make `mobile-validator` API Base URL Environment-Configurable**
   * **Root Cause:** `mobile-validator/lib/services/api_service.dart` hardcodes `http://10.0.2.2:8000/api` (Android) and `http://127.0.0.1:8000/api` (iOS/desktop).
   * **Required Fix:** Read `const String.fromEnvironment('API_BASE_URL', defaultValue: ...)` so staging and production Flutter builds point to the live API without code edits.

### Priority 2 (Polish & Hardening)

6. **Production JWT Signing Key Length:** Pytest flagged `InsecureKeyLengthWarning` for the local 28-byte `SECRET_KEY`; ensure production `SECRET_KEY` is ≥ 32–64 random bytes.
7. **Deterministic Pagination Ordering:** Add explicit `ordering = ["price", "id"]` on `TicketType` to eliminate DRF `UnorderedObjectListWarning`.
8. **Staticfiles Directory in Docker Image:** Run `collectstatic --noinput` (or create `/app/staticfiles`) in the Django Docker build to remove the startup warning.

---

## 5. Current Automated Verification Baseline

* **Backend (`pytest tests/test_security_and_pgvector.py`):** **25/25 passing** against PostgreSQL 17 + `pgvector`.
* **Frontend:** `npx eslint src --quiet` (**0 errors**), `npx vitest run` (**34/34 passing**), `npm run build` clean.
* **Docker Local Stack:** All 8 services (`db`, `redis`, `django`, `celery`, `fastapi`, `minio`, `elasticmq`, `mailpit`) verified healthy.
