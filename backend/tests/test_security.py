import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import Settings
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)


def test_password_hash_is_argon2id_and_verifies() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "correct horse battery staple")
    assert not verify_password(hashed, "wrong password")


def test_verify_password_without_user_is_false() -> None:
    assert verify_password(None, "dummy-password-for-timing-equalisation") is False


def test_verify_password_with_garbage_hash_is_false() -> None:
    assert verify_password("not-a-hash", "anything") is False


def test_access_token_round_trip(test_settings: Settings) -> None:
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    claims = decode_access_token(test_settings, create_access_token(test_settings, user_id, org_id))
    assert claims.user_id == user_id
    assert claims.organization_id == org_id


def test_expired_access_token_rejected(test_settings: Settings) -> None:
    old = datetime.now(UTC) - timedelta(hours=1)
    token = create_access_token(test_settings, uuid.uuid4(), uuid.uuid4(), now=old)
    with pytest.raises(InvalidTokenError):
        decode_access_token(test_settings, token)


def test_token_signed_with_other_key_rejected(test_settings: Settings) -> None:
    forged = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "org": str(uuid.uuid4()),
            "type": "access",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        "some-other-secret-that-is-long-enough-000000",
        algorithm="HS256",
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(test_settings, forged)


def test_wrong_token_type_rejected(test_settings: Settings) -> None:
    token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "org": str(uuid.uuid4()),
            "type": "refresh",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        test_settings.jwt_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(test_settings, token)


def test_refresh_token_hash_is_stable_and_not_the_token() -> None:
    assert hash_refresh_token("abc") == hash_refresh_token("abc")
    assert hash_refresh_token("abc") != "abc"


def test_short_jwt_secret_rejected() -> None:
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(_env_file=None, jwt_secret_key="short")


def test_production_requires_secure_cookies() -> None:
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(_env_file=None, jwt_secret_key="x" * 40, app_env="production")
