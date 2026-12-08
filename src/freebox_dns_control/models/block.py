from pydantic import BaseModel
from datetime import datetime
from typing import Optional


class Block(BaseModel):
    id: int
    target_type: str
    target_id: str
    started_at: datetime
    expires_at: datetime
    active: bool
    reason: Optional[str]

    model_config = {"from_attributes": True}
