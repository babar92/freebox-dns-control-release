from pydantic import BaseModel
from typing import Optional
from datetime import datetime


class Profile(BaseModel):
    id: Optional[int] = None
    name: str
    color: Optional[str] = "#3b82f6"
    avatar: Optional[str] = "👤"
    daily_limit_minutes: Optional[int] = 360
    bonus_minutes: Optional[int] = 0
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}
