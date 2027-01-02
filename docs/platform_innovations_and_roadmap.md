# NeoEvent Platform Innovations & Feature Roadmap

**Last Updated:** December 30, 2026  
**Active Feature Branch:** `feat/platform-innovations` (in both `backend/` and `frontend/`)  
**Status:** Core platform hardening + 4 innovative features implemented & verified; 2 innovative features documented below and paused for the next phase.

---

## 1. Platform Overview & Client Architecture

NeoEvent is a 3-client, 2-service event management and AI photo-delivery platform:

| Component | Stack | Primary Users |
|---|---|---|
| **Backend API (`backend/`)** | Django 6 + DRF + Celery + PostgreSQL 17 (`pgvector`) + Redis + MinIO/S3 + ElasticMQ/SQS | All clients |
| **AI Microservice (`backend/media_classifier/`)** | FastAPI + InsightFace `buffalo_l` (`w600k_r50.onnx` + `det_10g.onnx`) | Internal (triggered via Celery/SQS with `X-Internal-API-Key`) |
| **Web Application (`frontend/`)** | React 19 + Vite 5 | Guests, Attendees, Event Owners, Vendors/Creatives, Platform Admins |
| **Mobile Validator App (`mobile-validator/`)** | Flutter (Android / iOS) | On-site Gate Staff / Validators (QR ticket check-in & badge printing) |

---

## 2. Implemented Features (Production-Ready)

### A. Live Event Photo Wall & Venue QR Kiosk *(Innovation #1)*
Turns NeoEvent into a real-time interactive centerpiece on venue screens and projectors.
* **Backend Endpoint:** `GET /api/photos/events/<uuid:event_id>/live-wall/` (`LivePhotoWallView`)
  * Publicly accessible for public events with public gallery enabled; private events or disabled galleries require owner auth or `?token=<share_token>`.
  * Returns latest photos, live counters (`total_photos`, `matched_attendees_count`, `total_faces_detected`), and a crisp base64 PNG QR code (`qr_code_data_uri`) linking guests to `/register/<event_id>` (including `?invite=<share_token>` for private events).
* **Frontend Route:** `/events/:eventId/live-wall` (`LivePhotoWall.jsx`), launched directly from **Organizer Event Details → Gallery → Live Wall**.
* **Capabilities:** Full-screen cinema mode, **Spotlight** (Ken Burns smooth zoom + clickable bottom filmstrip) & **Mosaic** grid views, Play/Pause, Fullscreen toggle, automatic 8-second live polling with `Just Uploaded` highlights, and a right-side **Venue QR Kiosk** panel.

### B. Branded Share Cards & Instant Social Stories *(Innovation #2)*
Creates a built-in organic viral loop that credits photographers and promotes both the event and NeoEvent.
* **Frontend Component:** `ShareCardModal.jsx` (100% client-side HTML5 Canvas — zero server rendering cost), wired into both `PhotoGallery.jsx` and `EventConsole.jsx` (on photo cards and inside the lightbox).
* **Capabilities:**
  * Formats: **Story (9:16 — 1080×1920)** for Instagram/WhatsApp Stories and **Post (4:5 — 1080×1350)** for feeds.
  * Themes: **Midnight Gold**, **Cinematic Bleed**, and **Editorial Ivory**.
  * Toggleable overlays: Event title/date/venue, Photographer credit, and `NEOEVENT AI` brand badge.
  * 1-click **Download PNG** and native **Share Story** via Web Share API (`navigator.share`).

### C. Searchable Vendor Marketplace & 1-Click Event Invite *(Innovation #3)*
Activates existing vendor portfolios and verified attendee ratings into a two-sided creative marketplace.
* **Backend Endpoint:** `GET /api/vendors/marketplace/` (`VendorMarketplaceListView`)
  * Server-side filtering by `?q=`, `?subtype=`, `?location=`, `?min_rating=`, and sorting (`top_rated`, `most_experienced`, `rate_asc`, `rate_desc`, `newest`).
  * Returns live SQL-annotated `average_rating`, `rating_count`, `events_completed`, dynamic filter `facets`, and up to 3 `portfolio_previews` per vendor.
* **Frontend Route:** `/vendors` (`VendorMarketplace.jsx`), linked via **Creatives** in `Navbar.jsx`.
* **Capabilities:** Hero search + location + sort bar, dynamic category pills, adaptive 3-photo portfolio collage cards, verified business badges, direct **View Portfolio** links (`/p/:slug`), and a 1-click **Invite** modal for logged-in Event Owners (`POST /api/events/<event_id>/vendors/invite/`).

### D. Smart Organizer Analytics & AI Match Pulse *(Innovation #4)*
Provides enterprise-grade post-event reporting and real-time visibility into AI photo delivery ROI.
* **Backend Endpoint:** `GET /api/events/<uuid:id>/analytics/` (`EventAnalyticsView`, restricted to event owner or `ADMIN`).
* **Frontend Component:** `AnalyticsTab.jsx` inside `OrganizerEventDetails.jsx`.
* **Capabilities:**
  * **KPI Pulse Strip** (SVG progress rings): Check-In Rate, Capacity Fill & Revenue, AI Match Coverage (`matched / opted-in`), and Average AI Confidence.
  * **AI Photo Pipeline Pulse:** Segmented pipeline health bar (`Matched`, `Faces Indexed`, `No Faces`, `Pending`, `Failed`) + `Opted In → Matched → Emailed` funnel.
  * **Registration Velocity:** Daily signup bar chart.
  * **Ticket Tier Performance:** Sold vs. capacity bars and revenue per tier.
  * **Photographer Leaderboard:** Ranked by photos uploaded, faces indexed, and unique guests matched.
  * **Export CSV Report:** 1-click client-side executive summary CSV download.

### E. Foundational Upgrades Completed Alongside These Innovations
* **Private Events & Shareable Invite Links:** `Event.share_token` (`events/0021`), `?invite=` validation across event detail, ticket types, and registration, plus `POST /api/events/<id>/regenerate-share-link/`.
* **Event Archiving & Guarded Permanent Delete:** `Event.is_archived` / `archived_at` (`events/0022`). `DELETE /api/events/<id>/delete/` archives events that have photos or registrations (preserving attendees' **My Memories** albums and payment history), hard-deleting only empty drafts or explicit `?force=true` requests after typing the event title. Includes `POST /api/events/<id>/restore/`.
* **AI Photo-Matching & Biometric Privacy (`buffalo_l`):**
  * Upgraded InsightFace to `buffalo_l` (`w600k_r50.onnx` + `det_10g.onnx`, default `FACE_MATCH_COSINE_THRESHOLD=0.6`).
  * Live biometric status (`NOT_SET`, `PROCESSING`, `READY`, `NO_FACE`, `FAILED`) in `BiometricIdentity` (`accounts/0011`) and `ProfileSettings.jsx`.
  * Retroactive matching (`POST /match-user-event`) on selfie updates and post-registration `PATCH /api/attendee/registrations/<id>/ai-consent/`.
  * **Guest Account Claim:** Shadow users created during guest registration can claim their account via OTP verification (`/signup/attendee?claim=1&next=...`), preserving their registration selfie and matched photos.
  * **Right to be Forgotten:** `DELETE /api/profile/biometrics/` wipes `BiometricIdentity`, clears `reference_image`, revokes `ai_consent`, and deletes AI `UserPhoto` links; S3/MinIO reference selfies use 15-minute presigned GET URLs.
  * **Reliability:** `transaction.on_commit()` task dispatch in `core/sqs.py`, `UserPhoto.notified_at` (`photos/0007`) to prevent duplicate gallery-ready emails, `max_length=500` on `Photo` URL fields (`photos/0006`), and URL percent-encoding for filenames with spaces.
* **Attendee Hub & Editorial Gallery:** `GET /api/photos/my-albums/` powers dynamic Bento photo albums grouped per event in `MyTickets.jsx`; `PhotoGallery.jsx` features an event hero banner, 3-column Masonry / Grid toggle, floating glass selection dock, and keyboard lightbox.
* **Logged-In Registration UX:** `Registration.jsx` auto-fills and locks the logged-in user's account email and automatically reuses their saved Biometric Vault selfie when on file.

---

## 3. Deferred Innovative Features (Paused — Next Phase Roadmap)

The following two innovative features were intentionally paused for the next development phase:

### Planned #1: Photo Monetization — Watermarked Preview → Paid High-Res Unlock
* **Goal:** Create a second revenue engine for events with free or low-cost tickets (weddings, graduations, marathons, galas).
* **Planned Behavior:**
  * Organizers/photographers toggle **"Paid Gallery"** on an event and set either a per-photo price or an **"Unlock All My Photos"** bundle price.
  * Attendees still receive instant AI face matching and view **watermarked previews** (`Photo.media_file`) for free.
  * Clicking **Unlock High-Res Originals** initiates a **Paystack** checkout; upon verified webhook/payment (`PhotoPurchase` model), `PhotoGallery`, `EventConsole`, and `PersonalGalleryZipView` serve the unwatermarked `Photo.raw_media_file` originals and record platform/photographer revenue splits.
* **Key Existing Building Blocks:** Pillow watermarking task (`events/tasks.py`), dual `media_file` / `raw_media_file` fields on `Photo`, and HMAC-verified Paystack integration (`payments/`).

### Planned #2: Browser-Based QR Gate Scanner (`/validator/scanner`)
* **Goal:** Complement the Flutter `mobile-validator` app with a zero-install mobile web scanner for volunteer ushers and organizers.
* **Planned Behavior:**
  * Mobile-responsive web route `/validator/scanner` (accessible to `VALIDATOR`, `OWNER`, and `ADMIN` roles) using device camera QR scanning (`html5-qrcode`) + manual registration code/name search.
  * Real-time check-in headcount, instant audio/visual feedback for valid vs. already-checked-in tickets, and 1-click HTML badge print preview.
* **Key Existing Building Blocks:** `POST /api/tickets/validator/checkin/`, `GET /api/tickets/validator/search/`, `GET /api/tickets/badge/<code>/`, and `POST /api/tickets/validator/mark-badge-printed/`.

---

## 4. Verification Baseline

As of the latest commits on `feat/platform-innovations`:
* **Backend (`pytest tests/test_security_and_pgvector.py`):** 25 automated Postgres + `pgvector` tests passing (covering pgvector HNSW indexes, consent gates, IDOR protection, Paystack HMAC, private event invite links, guest account claim, biometric privacy, event archiving, Live Photo Wall, Vendor Marketplace, and Organizer Analytics).
* **Frontend:** `npx eslint src --quiet` (`0` errors), `npx vitest run` (`34/34` passing), `npm run build` clean.
