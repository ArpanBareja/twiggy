import uuid

import pytest


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:8]}@twiggy-test.dev"


def test_signup_login_and_profile(client):
    email = _email()
    r = client.post(
        "/api/auth/signup",
        json={"email": email, "password": "s3cret-pass", "name": "Asha", "diet": "vegetarian",
              "allergens": ["peanuts"], "city": "bangalore", "locality": "Koramangala"},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    user = r.json()["user"]
    assert user["diet"] == "veg"
    assert user["allergens"] == ["peanut"]
    assert user["city"] == "Bengaluru"
    assert user["locality"] == "Koramangala"

    assert client.post("/api/auth/login", json={"email": email, "password": "wrong-pass"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": email.upper(), "password": "s3cret-pass"})
    assert r.status_code == 200
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    r = client.put("/api/me", json={"city": "Pune", "locality": "Kothrud", "budget": 500}, headers=headers)
    assert r.status_code == 200
    assert r.json()["city"] == "Pune" and r.json()["default_budget"] == 500


def test_duplicate_email_rejected(client):
    body = {"email": _email(), "password": "s3cret-pass"}
    assert client.post("/api/auth/signup", json=body).status_code == 201
    r = client.post("/api/auth/signup", json=body)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "EMAIL_TAKEN"


def test_unknown_diet_is_422(client):
    r = client.post("/api/auth/signup", json={"email": _email(), "password": "s3cret-pass", "diet": "keto"})
    assert r.status_code == 422


def test_missing_or_bad_token_is_401_with_www_authenticate(client):
    r = client.get("/api/me")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"
    assert client.get("/api/me", headers={"Authorization": "Bearer tg_nope"}).status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer not.a.jwt"}).status_code == 401


def test_api_tokens_create_list_revoke(client):
    r = client.post("/api/auth/signup", json={"email": _email(), "password": "s3cret-pass"})
    jwt_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    r = client.post("/api/me/tokens", json={"label": "Claude Desktop"}, headers=jwt_headers)
    assert r.status_code == 201
    token, token_id = r.json()["token"], r.json()["id"]
    assert token.startswith("tg_")

    token_headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/me", headers=token_headers).status_code == 200

    listed = client.get("/api/me/tokens", headers=jwt_headers).json()["tokens"]
    assert listed[0]["label"] == "Claude Desktop"
    assert "token" not in listed[0]  # the raw token is never shown again

    assert client.delete(f"/api/me/tokens/{token_id}", headers=jwt_headers).status_code == 204
    assert client.get("/api/me", headers=token_headers).status_code == 401


def test_eval_token_contract(client):
    r = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanuts", "nuts"], "city": "Mumbai", "budget": 400, "extra": 1},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["token"].startswith("tg_")
    assert body["profile"]["diet"] == "veg"
    assert body["profile"]["allergens"] == ["peanut", "tree_nut"]
    assert body["profile"]["city"] == "Mumbai"
    assert body["profile"]["default_budget"] == 400

    me = client.get("/api/me", headers={"Authorization": f"Bearer {body['token']}"}).json()
    assert me["id"] == body["user_id"]


def test_eval_token_defaults_and_validation(client):
    r = client.post("/api/eval/token")
    assert r.status_code == 200
    assert r.json()["profile"]["city"] == "Bengaluru"
    assert r.json()["profile"]["diet"] == "nonveg"

    assert client.post("/api/eval/token", json={"diet": "keto"}).status_code == 422
    assert client.post("/api/eval/token", json={"city": "Atlantis"}).status_code == 422


def test_eval_users_cannot_log_in_with_a_password(client):
    r = client.post("/api/eval/token", json={})
    email = r.json()["profile"]["email"]
    assert client.post("/api/auth/login", json={"email": email, "password": "anything"}).status_code == 401


def test_eval_token_saves_locality(client):
    r = client.post("/api/eval/token", json={"city": "Bengaluru", "locality": "Koramangala"})
    assert r.status_code == 200
    p = r.json()["profile"]
    assert p["locality"] == "Koramangala"
    assert p["address_line"] == "Koramangala, Bengaluru"
    assert (p["lat"], p["lng"]) == (12.9352, 77.6245)


@pytest.mark.parametrize(
    "given,saved",
    [
        ("koramangala", "Koramangala"),
        ("  HSR layout ", "HSR Layout"),
        ("hsr", "HSR Layout"),
        ("Indranagar", "Indiranagar"),  # small typo
    ],
)
def test_locality_matching_is_lenient(client, given, saved):
    r = client.post("/api/eval/token", json={"city": "Bengaluru", "locality": given})
    assert r.status_code == 200, r.text
    assert r.json()["profile"]["locality"] == saved


@pytest.mark.parametrize("bad", ["string", "Whitefield", "Bandra West"])  # Bandra is Mumbai, not Bengaluru
def test_unknown_locality_is_rejected_not_silently_replaced(client, bad):
    r = client.post("/api/eval/token", json={"city": "Bengaluru", "locality": bad})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "INVALID_LOCALITY"
    assert "Koramangala" in err["details"]["localities"]


def test_profile_update_with_bad_locality_changes_nothing(client):
    r = client.post("/api/eval/token", json={"city": "Bengaluru", "locality": "Jayanagar", "diet": "veg"})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    r = client.put("/api/me", json={"diet": "jain", "locality": "Nowhere"}, headers=h)
    assert r.status_code == 422
    me = client.get("/api/me", headers=h).json()
    assert me["locality"] == "Jayanagar" and me["diet"] == "veg"
    r = client.put("/api/me", json={"locality": "malleshwaram"}, headers=h)
    assert r.json()["locality"] == "Malleshwaram"
