import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import data_chat_agent
from app.ai.llm_provider import llm_available_for
from app.core.dependencies import get_current_user, get_owned_dataset
from app.core.rate_limit import rate_limit_user
from app.database.connection import get_db
from app.models import ChatMessage, User
from app.schemas.misc import ChatRequest
from app.services import data_loader, pipeline

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/{dataset_id}", dependencies=[rate_limit_user("chat", 40)])
def ask(dataset_id: int, body: ChatRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    session_id = body.session_id or str(uuid.uuid4())
    # Conversational context = the previous executed plan in this session (owned by this user).
    prev = db.scalar(select(ChatMessage).where(
        ChatMessage.session_id == session_id, ChatMessage.dataset_id == ds.id, ChatMessage.user_id == user.id,
        ChatMessage.role == "assistant").order_by(ChatMessage.id.desc()).limit(1))
    context = None
    if prev and prev.payload:
        context = {"question": prev.payload.get("question"), "plan": prev.payload.get("plan")}
    df = data_loader.load_dataset_frame(ds)
    analytics = ds.analytics if ds.analytics and ds.analytics.get("data_version") == ds.data_version else None
    if analytics is None and any(w in body.question.lower() for w in ("anomal", "outlier", "unusual")):
        analytics = pipeline.get_analytics(db, ds)
    res = data_chat_agent.answer(body.question, ds.profile, df, analytics, context, allow_llm=llm_available_for(user))
    db.add(ChatMessage(dataset_id=ds.id, user_id=user.id, session_id=session_id, role="user", content=body.question))
    db.add(ChatMessage(dataset_id=ds.id, user_id=user.id, session_id=session_id, role="assistant", content=res["answer"],
                       payload={"question": body.question, "plan": res["plan"], "planner": res["planner"],
                                "result": {"columns": res["result"].get("columns"), "rows": res["result"].get("rows", [])[:50]},
                                "chart": res["chart"]}))
    db.commit()
    return {"session_id": session_id, **res}


@router.get("/{dataset_id}/history")
def history(dataset_id: int, session_id: str | None = Query(None, max_length=36),
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    stmt = select(ChatMessage).where(ChatMessage.dataset_id == ds.id, ChatMessage.user_id == user.id)
    if session_id:
        stmt = stmt.where(ChatMessage.session_id == session_id)
    msgs = list(db.scalars(stmt.order_by(ChatMessage.id.desc()).limit(100)))[::-1]
    return {"messages": [{"id": m.id, "session_id": m.session_id, "role": m.role, "content": m.content,
                          "payload": m.payload, "created_at": m.created_at.isoformat()} for m in msgs],
            "suggestions": data_chat_agent.suggestions(ds.profile) if ds.profile else []}
