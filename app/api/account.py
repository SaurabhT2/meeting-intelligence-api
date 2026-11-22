from fastapi import APIRouter, Depends

from app.api.dependencies import get_current_account
from app.schemas.account import AuthenticatedAccount

router = APIRouter()


@router.get("/me", response_model=AuthenticatedAccount, tags=["account"])
def get_my_account(
    account: AuthenticatedAccount = Depends(get_current_account),
) -> AuthenticatedAccount:
    return account
