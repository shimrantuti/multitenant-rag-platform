from uuid import UUID
from pydantic import BaseModel, EmailStr


class SignupRequest(BaseModel):
    org_name: str
    email: EmailStr
    password: str


class UserResponse(BaseModel):
    id: UUID
    email: EmailStr
    org_id: UUID
    role: str

    class Config:
        from_attributes = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"