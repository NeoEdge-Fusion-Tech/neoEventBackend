# Neoevents Platform - Backend 📸🤖

Neoevents is a scalable, AI-powered event management system built around event creation, vendor coordination, attendee registration, ticketing, and massive media distribution workflows.

It utilizes advanced Deep Learning facial recognition (`InsightFace`) and high-performance vector databases (`pgvector`) to automatically sort, match, and distribute thousands of event photos directly to attendees via "Virtual Folders."

## 📚 Official Documentation

Before diving into the codebase, we highly recommend reading the core technical documents:

1. [Product Requirements Document (PRD)](docs/neoevents_prd.md): The overarching business logic, user personas, and strict role-based access control.
2. [System Architecture](docs/system_architecture.md): The "Bible". Explains how the microservices communicate, why the AI Engine is decoupled from Django, and the Direct-to-S3 bulk upload strategies.
3. [AI Classifier Engine](docs/ai_classifier.md): Deep dive into the math and logic behind the `FastAPI + InsightFace + pgvector` microservice.
4. [Architecture Overview](docs/architecture.md): Quick reference for user roles, API modules, and local startup scripts.
5. [Setup & Run Commands](.commands/setup.md): Complete reference for both the 5-container Docker Compose stack and the Native Ubuntu (`.venv`) fallback setup.

---

## 🏗️ Architecture Overview

The backend uses a decoupled, microservice-inspired architecture:

- **Orchestrator (Django 6.0 + DRF)**: Handles Authentication, RBAC permissions, Database ORM, Ticketing, Payments, and Business Logic.
- **AI Engine (FastAPI — `media_classifier/`)**: A standalone microservice on port `8002` that extracts 512-dimensional facial embeddings using OpenCV and InsightFace (`buffalo_s`) and maps them to attendees via SQLAlchemy and `pgvector`.
- **Task Queue (Celery + Redis / AWS SQS)**: Bridges Django and FastAPI asynchronously (`core/sqs.py`) so bulk photo uploads and transactional emails never block HTTP requests.
- **Database (PostgreSQL 17 + pgvector)**: Stores relational data alongside 512-dimensional `VectorField` embeddings (`accounts_biometricidentity` and `photos_photoface`) for native SQL cosine similarity searches.

---

## 🚀 Engineer Setup Guide: Local Development

We provide a fully isolated 5-container local development environment using Docker Compose (`db`, `redis`, `django`, `celery`, `fastapi`), plus a native Ubuntu `.venv` fallback documented in [`.commands/setup.md`](.commands/setup.md).

### 1. Configure the Environment
Ensure `.env.dev` is present in the `backend/` folder (you can copy from `.env.dev.example`). Setting `USE_S3=False` ensures local uploads save directly to the shared Docker `media_volume` mounted by both Django and FastAPI.

### 2. Start the Backend Infrastructure
Open your terminal in the `backend/` directory:
```bash
cd backend
./start_dev.sh -d
```
*(Alternatively, run `docker compose --env-file .env.dev -f docker/docker-compose.dev.yml up --build -d`)*

**Port Mappings (Local Dev):**
- **Django API**: `http://localhost:8000`
- **FastAPI Classifier**: `http://localhost:8002`
- **PostgreSQL (`pgvector:pg17`)**: Host port `5434` -> Container port `5432`
- **Redis (`redis:7-alpine`)**: Host port `6380` -> Container port `6379`

### 3. Verify the Setup
- **Swagger UI**: `http://localhost:8000/api/docs/`
- **ReDoc**: `http://localhost:8000/api/redoc/`
- **OpenAPI Schema (JSON/YAML)**: `http://localhost:8000/api/schema/`
- **FastAPI Docs**: `http://localhost:8002/docs`

*(To run management commands inside the container: `docker compose --env-file .env.dev -f docker/docker-compose.dev.yml exec django python manage.py migrate`)*

---

## 🔐 Authentication System

NeoEvents uses a **hybrid JWT authentication model** powered by `djangorestframework-simplejwt`:

1. **Access Token (`30m` lifetime)**: Returned in the JSON response body (`{"access": "..."}`) upon login (`/api/account/login/`), refresh (`/api/account/refresh/`), or profile switch (`/api/account/switch-profile/`). The frontend stores it in `sessionStorage` and attaches it via the `Authorization: Bearer <access_token>` header.
2. **Refresh Token (`7d` lifetime, rotated & blacklisted)**: Stored automatically in an `HttpOnly` cookie (`refresh_token`) via `res.set_cookie()`.
3. **Automatic Silent Refresh**: When an API call returns `401 Unauthorized`, the frontend Axios interceptor (`src/api/axios.js`) calls `POST /api/account/refresh/` with `withCredentials: true`, rotating the `HttpOnly` refresh cookie and issuing a fresh access token.

---

## 🧩 Core Modules

### `accounts/`
- Multi-role user model (`ADMIN`, `OWNER`, `VENDOR`, `ATTENDEE`, `VALIDATOR`) with dynamic role switching (`/api/account/switch-profile/`).
- Email OTP verification (`/api/auth/verify-email/`, `/api/auth/resend-otp/`) and password reset flows.
- `BiometricIdentity` storing 512-D `pgvector` facial encodings from attendee reference selfies.

### `events/`
- Event CRUD, slug/UUID resolution, duplication, and S3/Cloudinary presigned banner uploads.
- Vendor invitation lifecycle (invite by email, password setup, accept/decline, vendor assignment media uploads, attendee vendor ratings).
- Organizer attendee broadcasts (`EMAIL` / `SMS`).

### `tickets/`
- Multi-tier ticket types (`EventTicket`), promo codes (`PERCENTAGE` / `FIXED`), and capacity tracking.
- Attendee registration with optional biometric reference selfie upload, QR code generation, ticket transfer, and cancellation.
- Multi-day check-in tracking (`CheckInRecord`), CSV export, printable HTML badges, and dedicated Validator app endpoints.

### `vendors/`
- Vendor business customization (`VendorBusiness`), portfolio categories (`VendorGalleryCategory`), portfolio events (`VendorGalleryEvent`), media items (`VendorGallery`), and public vendor profiles (`/api/vendors/profile/<lookup>/`).

### `photos/`
- Attendee personal AI-mapped gallery (`/api/photos/events/<event_id>/my-gallery/`), public event gallery, photographer upload view, and organizer gallery with photographer filtering.
- Direct-to-S3 presigned bulk uploads, Cloudinary bulk confirmation, and single-photo multipart uploads.
- On-the-fly streaming `.zip` downloads for personal or selected photos.

### `payments/` & `notifications/`
- **Payments**: Paystack transaction initialization (`/api/payments/initialize/`) and verification (`/api/payments/verify/`), with automatic ticket issuance and invoice emailing on success.
- **Notifications**: Pluggable email (`ResendEmailBackend` / `DjangoSMTPEmailBackend`) and SMS (`TermiiSMSBackend` / `ConsoleSMSBackend`) services.
