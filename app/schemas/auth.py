from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr


class SignupRequest(BaseModel):
    org_name: str
    email: EmailStr
    password: str


class UserResponse(BaseModel):
    id: UUID
    email: EmailStr
    org_id: UUID
    role: str

    model_config = ConfigDict(from_attributes=True)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"