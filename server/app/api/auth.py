import logging
import uuid
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, status, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlmodel import Session

from app.core.config import settings
from app.database.client import get_session
from app.database.models import User

logger = logging.getLogger(__name__)

security = HTTPBearer(auto_error=False)

# Algorithms Supabase uses for asymmetric signing keys.
ASYMMETRIC_ALGORITHMS = {"ES256", "RS256"}


@lru_cache
def get_jwks_client() -> jwt.PyJWKClient:
    """Client for the project's public signing keys. It caches keys between requests."""
    base_url = settings.supabase_url.rstrip("/")
    return jwt.PyJWKClient(f"{base_url}/auth/v1/.well-known/jwks.json")


def verify_token(token: str) -> dict:
    """
    Return the claims of a Supabase access token, or raise if it cannot be verified.

    The header's `alg` only picks which of our own keys to check against. A token
    we have no key for is rejected, never read without verification.
    """
    alg = jwt.get_unverified_header(token).get("alg")

    if alg in ASYMMETRIC_ALGORITHMS and settings.supabase_url:
        key = get_jwks_client().get_signing_key_from_jwt(token).key
    elif alg == "HS256" and settings.supabase_jwt_secret:
        key = settings.supabase_jwt_secret
    else:
        raise jwt.InvalidAlgorithmError(f"No key configured for algorithm {alg!r}")

    return jwt.decode(
        token,
        key,
        algorithms=[alg],
        audience="authenticated",
        options={"require": ["exp", "sub"]},
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    token_query: str = Query(None, alias="token"),
    db: Session = Depends(get_session)
) -> User:
    token = credentials.credentials if credentials else token_query
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = verify_token(token)

        user_id_str = payload.get("sub")
        email = payload.get("email")
        user_metadata = payload.get("user_metadata", {})
        name = user_metadata.get("name") or user_metadata.get("full_name")
        
        if not user_id_str:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload")
            
        user_id = uuid.UUID(user_id_str)
        
        # Upsert user in database
        user = db.get(User, user_id)
        if not user:
            user = User(id=user_id, email=email or f"{user_id_str}@unknown.com", name=name)
            db.add(user)
            db.commit()
            db.refresh(user)
        elif name and user.name != name:
            user.name = name
            db.commit()
            db.refresh(user)
            
        return user
        
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired")
    except jwt.PyJWKClientConnectionError as e:
        # Not the user's fault, so do not answer 401: the client signs out on 401.
        logger.error("Could not fetch Supabase signing keys: %s", e)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Login service unavailable")
    except jwt.PyJWTError as e:
        logger.warning("Rejected token: %s", type(e).__name__)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid subject UUID in token")
