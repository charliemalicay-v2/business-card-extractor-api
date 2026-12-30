"""End-to-end checks of the README's use cases, against a running API.

Set API_BASE_URL to point somewhere other than http://localhost:8000. The tests create records
and delete the ones they created.
"""

import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import APIRequestContext, APIResponse, Page, Playwright

BASE_URL = os.environ.get("API_BASE_URL", "http://localhost:8000")
FILES = Path(__file__).parent.parent / "postman" / "files"
UNKNOWN_ID = "00000000-0000-0000-0000-000000000000"
FIELD_NAMES = ("name", "position", "company", "email", "phone")


def _file(name: str, mime_type: str = "image/png") -> dict:
    return {"name": name, "mimeType": mime_type, "buffer": (FILES / name).read_bytes()}


def _assert_error(response: APIResponse, status: int, error_code: str) -> None:
    assert response.status == status, response.text()
    assert response.json()["error_code"] == error_code


@pytest.fixture(scope="session")
def api(playwright: Playwright):
    context = playwright.request.new_context(base_url=BASE_URL)
    yield context
    context.dispose()


@pytest.fixture
def upload(api: APIRequestContext):
    created: list[str] = []

    def _upload(name: str = "card.png") -> dict:
        response = api.post("/cards", multipart={"file": _file(name)})
        assert response.status == 201, response.text()
        created.append(response.json()["id"])
        return response.json()

    yield _upload
    for card_id in created:
        api.delete(f"/cards/{card_id}")


def test_uc1_service_is_running(api: APIRequestContext):
    response = api.get("/health")

    assert response.status == 200
    assert response.json() == {"status": "ok"}


def test_uc2_card_without_qr_is_confirmed_but_unverified(upload):
    card = upload()

    assert card["status"] == "confirmed"
    assert {field["status"] for field in card["fields"].values()} == {"unverified"}


def test_uc2_disagreeing_qr_code_needs_review(upload):
    card = upload("card_qr_conflict.png")

    assert card["status"] == "needs_review"
    assert card["fields"]["company"]["status"] == "conflict"


@pytest.mark.parametrize(
    ("name", "mime_type", "status", "error_code"),
    [
        ("not_an_image.txt", "text/plain", 400, "unsupported_format"),
        ("fake_image.html", "image/png", 400, "invalid_image"),
        ("not_a_card.png", "image/png", 422, "not_a_business_card"),
    ],
)
def test_uc2_bad_upload_is_rejected(api: APIRequestContext, name, mime_type, status, error_code):
    _assert_error(api.post("/cards", multipart={"file": _file(name, mime_type)}), status, error_code)


def test_uc3_browse_newest_first_with_paging(api: APIRequestContext, upload):
    older, newer = upload()["id"], upload()["id"]

    first = api.get("/cards?page=1&page_size=1").json()["items"]
    second = api.get("/cards?page=2&page_size=1").json()["items"]

    assert [item["id"] for item in first + second] == [newer, older]
    assert "raw_ocr_text" not in first[0]


def test_uc3_review_queue_lists_only_records_needing_review(api: APIRequestContext, upload):
    conflict = upload("card_qr_conflict.png")["id"]

    items = api.get("/cards?status=needs_review&page_size=100").json()["items"]

    assert conflict in [item["id"] for item in items]
    assert {item["status"] for item in items} == {"needs_review"}


@pytest.mark.parametrize("query", ["page=0", "page_size=0", "page_size=101"])
def test_uc3_out_of_range_paging_is_rejected(api: APIRequestContext, query):
    _assert_error(api.get(f"/cards?{query}"), 400, "invalid_pagination")


def test_uc4_view_one_contact(api: APIRequestContext, upload):
    card_id = upload()["id"]

    card = api.get(f"/cards/{card_id}").json()

    assert card["raw_ocr_text"]
    assert card["image_url"] == f"/cards/{card_id}/image"
    _assert_error(api.get(f"/cards/{UNKNOWN_ID}"), 404, "record_not_found")


def test_uc5_image_is_served_safely(api: APIRequestContext, upload):
    card_id = upload()["id"]

    response = api.get(f"/cards/{card_id}/image")

    assert response.status == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.body() == (FILES / "card.png").read_bytes()
    assert api.get(f"/cards/{UNKNOWN_ID}/image").status == 404


def test_uc5_image_renders_in_a_browser(page: Page, upload):
    card_id = upload()["id"]

    page.goto(f"{BASE_URL}/cards/{card_id}/image")

    assert page.evaluate("document.images.length === 1 && document.images[0].naturalWidth > 0")


def test_uc6_resolve_a_review(api: APIRequestContext, upload):
    card = upload("card_qr_conflict.png")
    url = f"/cards/{card['id']}/review"
    company = card["fields"]["company"]
    assert company["value"] is None
    assert company["ocr_llm_value"] and company["qr_value"]
    _assert_error(api.patch(url, data={}), 400, "invalid_review_payload")

    resolution = {name: card["fields"][name]["qr_value"] for name in FIELD_NAMES
                  if card["fields"][name]["status"] == "conflict"}
    response = api.patch(url, data=resolution)

    assert response.status == 200
    assert response.json()["status"] == "confirmed"
    assert response.json()["fields"]["company"]["value"] == company["qr_value"]
    _assert_error(api.patch(url, data=resolution), 400, "invalid_review_payload")


def test_uc7_edit_fields(api: APIRequestContext, upload):
    url = f"/cards/{upload()['id']}"

    response = api.patch(url, multipart={"name_value": "Sarah C.", "optional_fields": json.dumps({"fax": "1"})})

    assert response.status == 200
    assert response.json()["fields"]["name"]["value"] == "Sarah C."
    assert response.json()["optional_fields"] == {"fax": "1"}
    api.patch(url, multipart={"name_value": ""})
    assert api.get(url).json()["fields"]["name"]["value"] == "Sarah C.", "an empty value must not clear a field"


def test_uc7_editing_a_field_does_not_clear_its_conflict(api: APIRequestContext, upload):
    card_id = upload("card_qr_conflict.png")["id"]

    card = api.patch(f"/cards/{card_id}", multipart={"company_value": "Edited Corp"}).json()

    assert card["fields"]["company"]["status"] == "conflict"
    assert card["status"] == "needs_review"


def test_uc7_replacing_the_image_keeps_the_fields(api: APIRequestContext, upload):
    card = upload()
    url = f"/cards/{card['id']}"

    response = api.patch(url, multipart={"file": _file("card_replacement.png")})

    assert response.status == 200
    assert response.json()["fields"] == card["fields"]
    assert api.get(f"{url}/image").body() == (FILES / "card_replacement.png").read_bytes()


def test_uc7_bad_update_is_rejected(api: APIRequestContext, upload):
    url = f"/cards/{upload()['id']}"

    _assert_error(api.patch(url, multipart={"optional_fields": '{"a": 1}'}), 400, "invalid_update_payload")
    _assert_error(api.patch(url, multipart={"file": _file("fake_image.html")}), 400, "invalid_image")


def test_uc8_remove_a_contact(api: APIRequestContext, upload):
    card_id = upload()["id"]

    assert api.delete(f"/cards/{card_id}").status == 204

    _assert_error(api.get(f"/cards/{card_id}"), 404, "record_not_found")
    _assert_error(api.delete(f"/cards/{card_id}"), 404, "record_not_found")
    assert api.get(f"/cards/{card_id}/image").status == 404
