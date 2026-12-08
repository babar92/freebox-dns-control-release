from pydantic import BaseModel
from datetime import datetime
from typing import Optional


class DnsQuery(BaseModel):
    id: int
    timestamp: datetime
    source_ip: str
    source_mac: Optional[str]
    domain: str
    query_type: str
    blocked: bool
    service_key: Optional[str]

    model_config = {"from_attributes": True}
