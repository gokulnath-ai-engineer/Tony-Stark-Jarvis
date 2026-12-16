from pydantic import BaseModel, ConfigDict
from typing import Optional
from datetime import datetime

class JarvisResponse(BaseModel):
    status: str
    response: str
    intent: Optional[str] = "unknown"
    confidence: Optional[float] = 0.0
    text_transcribed: Optional[str] = None
    error: Optional[str] = None

class ConversationHistory(BaseModel):
    id: int
    user_id: str
    message: str
    response: str
    intent: Optional[str]
    confidence: Optional[float]
    timestamp: datetime

    model_config = ConfigDict(from_attributes=True)
