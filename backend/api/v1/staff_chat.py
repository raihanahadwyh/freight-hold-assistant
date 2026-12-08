from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.dependencies import audit, require
from backend.models import User
from backend.schemas.api import ChatIn
from backend.services.staff_chat import ask

router = APIRouter(prefix="/staff-chat", tags=["staff-chat"])


@router.post("/query")
def query(body: ChatIn, user: User = Depends(require("staff_chat.use")), db: Session = Depends(get_db)):
    res = ask(db, user, body.question)
    audit(db, user, "staff_chat", "chat", None, "success", {"route": res["route"]})
    return res
