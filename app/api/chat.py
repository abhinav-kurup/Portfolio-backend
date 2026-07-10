# app/api/chat.py
import os
import json
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlite3 import Connection
from app.utils.query_logger import log_interaction

from app.db.connection import get_db
from app.core.logging import setup_logging
from app.models.chat import ChatRequest, ChatResponse
from app.services.pipeline import run_chat_pipeline, run_chat_pipeline_stream
from app.api.deps import get_admin_key

logger = setup_logging()


router = APIRouter(
    prefix="/chat",
    tags=["chat"],
)


@router.post(
    "/",
    responses={200: {"model": ChatResponse, "description": "Successful Response"}},
    summary="Portfolio chatbot",
    description="Ask questions about Abhinav's skills, projects, backend experience, and technical background. Supports streaming when stream=True is sent in payload.",
)
def chat(
    payload: ChatRequest,
    db: Connection = Depends(get_db),
):

    logger.info("Chat request received", extra={"payload": payload})
    
    if payload.stream:
        def event_generator():
            full_text = ""
            confidence = 0.0
            sources = []
            
            for event in run_chat_pipeline_stream(payload, db):
                if event["type"] == "content":
                    full_text += event["delta"]
                elif event["type"] == "metadata":
                    confidence = event.get("confidence", 0.0)
                    sources = event.get("sources", [])
                yield f"data: {json.dumps(event)}\n\n"
                
            # Log interaction after stream completes
            try:
                full_response = ChatResponse(
                    response=full_text,
                    confidence=confidence,
                    sources=sources,
                    metadata={}
                )
                log_interaction(payload, full_response)
            except Exception as e:
                logger.error(f"Failed to log streamed interaction: {e}")

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    response = run_chat_pipeline(payload, db)
    log_interaction(payload, response)
    return response

@router.get(
    "/logs",
    summary="Retrieve chat logs",
    description="Returns the chat logs stored in the JSON file. Requires admin API key.",
)
def get_chat_logs(admin_key: str = Depends(get_admin_key)):
    file_path = "data/chat_logs.json"
    if not os.path.exists(file_path):
        return {"logs": []}
    
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content:
                data = json.loads(content)
                return {"logs": data}
            return {"logs": []}
    except Exception as e:
        logger.error(f"Error reading chat logs: {e}")
        raise HTTPException(status_code=500, detail="Could not read chat logs")
