"""AI Assistant chat & conversation history endpoints."""
from __future__ import annotations

import uuid
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.graph import run_assistant_query
from app.auth.dependencies import get_current_user
from app.database import get_db
from app.models import AgentLog, Conversation, Message, User

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])


class ChatRequest(BaseModel):
    message: str
    conversation_id: str | None = None


@router.post("/chat")
def chat(
    body: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not body.message.strip():
        raise HTTPException(status_code=422, detail="Message cannot be empty")

    conv: Conversation | None = None
    if body.conversation_id:
        try:
            cid = uuid.UUID(body.conversation_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid conversation_id")
        conv = db.execute(
            select(Conversation).where(
                Conversation.id == cid,
                Conversation.store_id == current_user.store_id,
            )
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

    if conv is None:
        conv = Conversation(
            id=uuid.uuid4(),
            user_id=current_user.id,
            store_id=current_user.store_id,
            title=body.message.strip()[:120],
        )
        db.add(conv)
        db.flush()

    db.add(
        Message(
            id=uuid.uuid4(),
            conversation_id=conv.id,
            role="user",
            content=body.message.strip(),
        )
    )
    db.flush()

    state = run_assistant_query(
        db=db,
        user_query=body.message.strip(),
        store_id=current_user.store_id,
        user_id=current_user.id,
    )

    reply = state["final_response"]
    db.add(
        Message(
            id=uuid.uuid4(),
            conversation_id=conv.id,
            role="assistant",
            content=reply,
        )
    )
    conv.state_json = {
        "trace_id": state["trace_id"],
        "intent": state["intent"],
        "products": state["products"],
    }
    db.commit()

    return {
        "conversation_id": str(conv.id),
        "trace_id": state["trace_id"],
        "intent": state["intent"],
        "response": reply,
        "recommendations": state.get("recommendations", []),
        "purchase_order": state.get("purchase_order"),
        "forecast_results": state.get("forecast_results", []),
        "rag_results": state.get("rag_results", []),
        "ungrounded_numbers": state.get("ungrounded_numbers", []),
    }


@router.get("/conversations")
def list_conversations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    convs = db.execute(
        select(Conversation)
        .where(Conversation.store_id == current_user.store_id)
        .order_by(Conversation.updated_at.desc())
        .limit(20)
    ).scalars().all()
    return {
        "conversations": [
            {
                "id": str(c.id),
                "title": c.title,
                "created_at": c.created_at.isoformat(),
                "updated_at": c.updated_at.isoformat(),
            }
            for c in convs
        ]
    }


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid conversation_id")

    conv = db.execute(
        select(Conversation).where(
            Conversation.id == cid,
            Conversation.store_id == current_user.store_id,
        )
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    msgs = db.execute(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.asc())
    ).scalars().all()

    return {
        "id": str(conv.id),
        "title": conv.title,
        "messages": [
            {
                "id": str(m.id),
                "role": m.role,
                "content": m.content,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
    }


@router.get("/logs")
def list_agent_logs(
    limit: int = Query(default=30, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logs = db.execute(
        select(AgentLog)
        .where(AgentLog.store_id == current_user.store_id)
        .order_by(AgentLog.created_at.desc())
        .limit(limit)
    ).scalars().all()
    return {
        "logs": [
            {
                "id": str(l.id),
                "trace_id": l.trace_id,
                "agent": l.agent,
                "tool": l.tool,
                "args_json": l.args_json,
                "result_summary": l.result_summary,
                "latency_ms": l.latency_ms,
                "created_at": l.created_at.isoformat(),
            }
            for l in logs
        ]
    }
