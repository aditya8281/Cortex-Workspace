from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.core.db import (
    get_current_user,
    get_current_user_optional,
    get_db,
    oauth2_scheme,
    oauth2_scheme_optional,
)
from backend.app.services.privacy.access_control import AccessControlService

__all__ = [
    "get_current_user",
    "get_current_user_optional",
    "get_db",
    "oauth2_scheme",
    "oauth2_scheme_optional",
    "require_consent",
]


async def require_consent(
    consent_type: str,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Require a specific consent type for the current user.

    Raises HTTPException 403 if consent is not granted.
    """
    service = AccessControlService(db)
    if not service.check_consent(current_user.id, consent_type):
        raise HTTPException(
            status_code=403,
            detail=f"Consent required: {consent_type}. Please grant consent in privacy settings."
        )
