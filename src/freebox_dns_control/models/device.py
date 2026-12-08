from pydantic import BaseModel
from typing import Optional
from datetime import datetime


class Device(BaseModel):
    mac: str
    ip: Optional[str]
    name: Optional[str]
    type: Optional[str]
    last_seen: Optional[datetime]
    static: bool
    connected: bool = False
    interface_type: Optional[str] = None
    rx_rate: Optional[float] = None
    tx_rate: Optional[float] = None

    model_config = {"from_attributes": True}
