from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.dependencies import audit, require
from backend.models import User
from backend.rag.answer import answer
from backend.schemas.api import RagIn

router = APIRouter(prefix="/rag", tags=["rag"])


@router.post("/query")
def rag_query(body: RagIn, user: User = Depends(require("rag.query")), db: Session = Depends(get_db)):
    res = answer(body.question, include_cases=body.include_cases)
    audit(db, user, "rag_query", "rag", None, "success", {"no_match": res["no_match"], "mode": res.get("mode"),
                                                         "citations": len(res["citations"])})
    return res
