from pydantic import BaseModel, ConfigDict


class AuthenticatedAccount(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: str
    role: str
    email: str | None = None
