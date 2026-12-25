from datetime import datetime
from pydantic import BaseModel

class AnnouncementCreate(BaseModel):
    title: str
    body: str
    send_sms: bool = False

class AnnouncementResponse(BaseModel):
    id: int
    cooperative_id: int
    title: str
    body: str
    send_sms: bool
    created_by: int | None = None
    created_at: datetime
    # Only when posting with send_sms: how many texts went out, and why not more.
    sms_sent: int | None = None
    sms_message: str | None = None

    class Config:
        from_attributes = True
