from fastapi import APIRouter, Depends

from app.api.dependencies import get_current_account
from app.schemas.account import AuthenticatedAccount

router = APIRouter()
current_account_dependency = Depends(get_current_account)


@router.get("/me", response_model=AuthenticatedAccount, tags=["account"])
def get_my_account(
    account: AuthenticatedAccount = current_account_dependency,
) -> AuthenticatedAccount:
    return account
