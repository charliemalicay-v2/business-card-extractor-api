# business-card-extractor-api

REST API that extracts structured contact data (name, position, company, email, phone) from
business card images, using OpenCV + Tesseract OCR, QR code detection, and a locally-run
llama.cpp model, with reconciliation between OCR/LLM and QR-derived data.

See [.kiro/specs/business-card-extractor/](.kiro/specs/business-card-extractor/) for the full
requirements, design, and implementation task list.

## Prerequisites

- Python 3.11+
- [Docker](https://www.docker.com/) (for local PostgreSQL)
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) binary installed and on `PATH`
  - Windows: `winget install --id UB-Mannheim.TesseractOCR`
  - Debian/Ubuntu (including WSL): `sudo apt-get install tesseract-ocr`
- A C++ toolchain + `cmake` (needed to build `llama-cpp-python` from source)
  - Debian/Ubuntu (including WSL): `sudo apt-get install build-essential cmake`
  - Windows: install Visual Studio Build Tools (C++ workload), or install
    `llama-cpp-python` from a prebuilt wheel index instead of building from source
- A local GGUF model file for `llama-cpp-python` (e.g. a small instruct model in the 2-5GB
  range, such as `Qwen2.5-3B-Instruct-Q4_K_M.gguf` from Hugging Face)

## Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env: set LLM_MODEL_PATH to your downloaded GGUF file, adjust DATABASE_URL if needed

docker compose up -d          # starts local Postgres
alembic upgrade head          # creates the business_cards table
```

## Running the API

```bash
uvicorn app.main:app --reload
```

- API docs: http://localhost:8000/docs
- Health check: http://localhost:8000/health
- See [docs/API_USAGE.md](docs/API_USAGE.md) for endpoint reference and worked usage
  scenarios (upload, review-conflict resolution, listing, error handling).
- A ready-to-import Postman collection is available at
  [postman/business-card-extractor-api.postman_collection.json](postman/business-card-extractor-api.postman_collection.json),
  organized into **Health**, **Cards - Upload**, **Cards - Retrieval**, **Cards - Review**,
  **Cards - Update**, and **Cards - Delete** folders, with test scripts and a `card_id`
  variable that auto-chains between requests. Import it into Postman and set the `base_url` collection variable if
  not running on `localhost:8000`.

If the LLM model fails to load at startup (e.g. `LLM_MODEL_PATH` not set or the model file is
missing), the app still starts and serves requests, but `POST /cards` will return `503
extraction_service_unavailable` until the model is available.

## Use cases

The API serves two roles. A **client app** captures card images and reads back contacts. An
**operator** checks and corrects what was extracted. There is no authentication, so both roles
use the same endpoints and the API should only be exposed to trusted users.

| # | Use case | Actor | Endpoint |
|---|---|---|---|
| 1 | Check that the service is running | Client app | `GET /health` |
| 2 | Turn a card photo into a contact | Client app | `POST /cards` |
| 3 | Browse contacts and find those awaiting review | Client app, operator | `GET /cards` |
| 4 | View one contact and its raw OCR text | Client app, operator | `GET /cards/{id}` |
| 5 | View the original card image | Operator | `GET /cards/{id}/image` |
| 6 | Resolve disagreements between the print and the QR code | Operator | `PATCH /cards/{id}/review` |
| 7 | Correct a contact or replace its image | Operator | `PATCH /cards/{id}` |
| 8 | Remove a contact | Operator | `DELETE /cards/{id}` |

### 1. Check that the service is running

`GET /health` returns `200 {"status": "ok"}`. It only shows that the web server is up; it does
not check the database, storage or LLM model.

### 2. Turn a card photo into a contact

**Goal:** save a person's details without typing them.

1. The client sends a PNG or JPEG (up to 10 MB by default) as the `file` form field to
   `POST /cards`.
2. The API checks that the image looks like a business card, reads its text and QR code,
   extracts the fields and compares the two sources.
3. It returns `201` with the record. The status is `confirmed` if no field disagrees, or
   `needs_review` if one does (continue with use case 6).

**If it fails:** `400` for an unsupported or invalid file, `413` if it is too large, `422` if
it is not recognised as a business card (including when no text can be read), `502` if the image
cannot be stored, and `503` if the LLM model is unavailable.

`confirmed` does not mean a person has checked the record. A card without a QR code has nothing
to compare against, so its fields are marked `unverified` and the record is `confirmed`.

### 3. Browse contacts and find those awaiting review

`GET /cards` lists records, newest first. Use `page` (from 1) and `page_size` (1-100, default
20) to page through them. `GET /cards?status=needs_review` gives the operator's work queue.
List items omit the raw OCR text.

### 4. View one contact

`GET /cards/{id}` returns each field's value, status and both candidates (`ocr_llm_value` and
`qr_value`), plus `raw_ocr_text` and `image_url`. It returns `404` for an unknown id.

### 5. View the original card image

Open the record's `image_url` to check a value against the card itself. With local storage it
points to `GET /cards/{id}/image`; with S3 or Supabase it is a link to that service.

### 6. Resolve a review

**Goal:** decide the correct value where the printed text and the QR code disagree.

1. Find the record with `GET /cards?status=needs_review`.
2. Compare the candidates for each field whose status is `conflict`.
3. Send the chosen values, for example `{"company": "Acme Corporation"}`, to
   `PATCH /cards/{id}/review`. You can send any value, not only one of the candidates.
4. The record becomes `confirmed` once no field is in `conflict`.

It returns `400` if the record is not pending review or the body names no field.

### 7. Correct a contact or replace its image

`PATCH /cards/{id}` takes form fields: `name_value`, `position_value`, `company_value`,
`email_value`, `phone_value`, `optional_fields` (a JSON object of strings, which replaces the
existing one) and `file` (a new image).

- A new image is stored as is. Fields are not extracted from it again.
- Editing a field does not clear its `conflict` status. Use case 6 does that.
- This endpoint cannot set a field to empty.

### 8. Remove a contact

`DELETE /cards/{id}` removes the record and its stored image, and returns `204`. It returns
`404` if the record is already gone.

See [docs/API_USAGE.md](docs/API_USAGE.md) for full request and response examples.

## Running tests

```bash
pytest
```

Integration and end-to-end tests require the local Postgres container from `docker compose up
-d` to be running. Tests use their own `business_cards_test` database, which they create and
migrate automatically, so your development data is left alone. To point them elsewhere, set
`TEST_DATABASE_URL`; its database name must end in `_test`. Some tests exercise real OCR/LLM behavior only when Tesseract and a real GGUF
model are actually available in the environment; otherwise those dependencies are faked for
unit-test isolation (see `.kiro/specs/business-card-extractor/tasks.md` for details on what has
and hasn't been verified against real dependencies).

To run the Postman collection from the command line against a running API (test files are in
`postman/files/`; it creates and deletes records, so don't point it at data you care about):

```bash
npx newman run postman/business-card-extractor-api.postman_collection.json --working-dir postman
```

To run the [use case](#use-cases) checks in `e2e/` with Playwright against a running API
(set `API_BASE_URL` if it is not on `localhost:8000`):

```bash
pip install -r e2e/requirements.txt
playwright install chromium
pytest e2e
```

## Release Notes

### 0.4.0 ([#6](../../pull/6), [#7](../../pull/7), [#8](../../pull/8), [#9](../../pull/9))
- Added real image persistence: uploaded card images are now stored via a pluggable backend
  (`local` disk, AWS S3, or Supabase Storage, selected by `IMAGE_STORAGE_BACKEND`) instead of
  only recording the original filename.
- Every card response now includes an `image_url` (`/cards/{id}/image` for the local backend, a
  presigned/public URL for S3/Supabase, or `null` if the record has no stored image).
- Added `GET /cards/{id}/image` to stream a locally-stored image directly.
- Added full update/delete CRUD: `PATCH /cards/{id}` (partial field updates and/or image
  replacement) and `DELETE /cards/{id}` (removes the record and its stored image).
- Storage backend failures now map to a clean `502 image_storage_unavailable` response instead
  of an unhandled error.
- See [.kiro/specs/image-crud-records/](.kiro/specs/image-crud-records/) for the full
  requirements, design, and task list.

### 0.3.1 ([#5](../../pull/5))
- Enabled CORS so a browser frontend can call the API: allowed origins are configured via the
  `CORS_ALLOWED_ORIGINS` env var (default `http://localhost:3000`), with allowed methods/headers
  narrowed instead of wildcarded.
- Added unit tests covering `cors_origins` parsing and documented the new env var in
  `.env.example`.

### 0.3.0 ([#3](../../pull/3))
- Fixed the `POST /cards` shape-classification check incorrectly rejecting valid business card
  photos: `check_shape()` now unions the bounding boxes of all detected contours instead of
  relying on the single largest one, and falls back to the raw image dimensions when no contours
  are detected at all.
- Added regression tests covering fragmented card outlines and the no-contours fallback path.

### 0.2.0 ([#2](../../pull/2))
- Implemented the full extraction pipeline: image upload -> OpenCV/Tesseract OCR + classification
  -> QR detection/parsing -> local llama.cpp field extraction -> reconciliation -> PostgreSQL
  persistence.
- Implemented the REST API: `POST /cards`, `GET /cards/{id}`, `GET /cards`,
  `PATCH /cards/{id}/review`.
- Added the Alembic migration for the `business_cards` table, Docker Compose for local Postgres,
  and 80 passing tests (unit, integration against real Postgres, and e2e fixture tests).
- Sanitized error responses and fixed remaining review comments (CI, docs, list payload,
  healthcheck).

### 0.1.0 ([#1](../../pull/1))
- Added the spec-driven planning docs for the Business Card Extractor API: EARS-format
  requirements, FastAPI/OpenCV/Tesseract/llama.cpp architecture design, and a sequenced
  implementation task list.
