# app/services/chat/pipeline.py

from __future__ import annotations

from sqlite3 import Connection
from typing import Any, Generator

from app.models.chat import ChatRequest, ChatResponse
from app.services.faq import find_faq_match
from app.services.guardrails import is_in_scope
from app.services.llm import generate_answer, condense_query, generate_answer_stream
from app.services.prompts import NO_CONTEXT_RESPONSE, OUT_OF_SCOPE_RESPONSE
from app.services.retrievel_normalised import retrieve_context
from app.core.config import settings
from app.services.knowledge_graph.retriever import (
    extract_query_entities,
    get_graph_context_string,
)
from app.core.logging import setup_logging

logger = setup_logging()


def run_chat_pipeline(payload: ChatRequest, db: Connection) -> ChatResponse:
    original_query = payload.message.strip()
    history = payload.history
    
    search_query = condense_query(original_query, history)

    if not is_in_scope(search_query):
        return ChatResponse(**OUT_OF_SCOPE_RESPONSE)

    faq_match = find_faq_match(original_query, db)
    if faq_match is not None:
        return ChatResponse(
            response=faq_match["answer"],
            confidence=faq_match["score"],
            sources=[f"faq:{faq_match['id']}"]
        )

    seed_entity_ids = extract_query_entities(search_query, db)
    chunks = retrieve_context(search_query, db, seed_entity_ids=seed_entity_ids, limit=settings.MAX_CHUNKS_RETRIEVED)

    if not chunks:
        return ChatResponse(**NO_CONTEXT_RESPONSE)

    import json
    context = "\n\n".join(
        f"[SOURCE: {chunk['title']}]\n[METADATA: {json.dumps(chunk['metadata'])}]\n{chunk['content']}"
        for chunk in chunks
    )

    # --- NEW: append graph facts to context ---
    # seed_entity_ids is already extracted above
    graph_facts = get_graph_context_string(seed_entity_ids, db)
    if graph_facts:
        logger.info(f"  [KG Context] Injecting {len(graph_facts.splitlines()) - 1} graph facts into LLM context")
        context = graph_facts + "\n\n" + context

    response = generate_answer(original_query, context)

    if not response.sources:
        response.sources = [f"doc:{chunk['id']}" for chunk in chunks]

    # if not response.follow_ups:
    #     response.follow_ups = [
    #         "What backend technologies does Abhinav use?",
    #         "What projects has Abhinav built?",
    #     ]

    return response


def run_chat_pipeline_stream(payload: ChatRequest, db: Connection) -> Generator[dict[str, Any], None, None]:
    """Retrieval, validation, and generation pipeline yielding SSE stream events."""
    original_query = payload.message.strip()
    history = payload.history
    
    search_query = condense_query(original_query, history)

    if not is_in_scope(search_query):
        yield {"type": "content", "delta": OUT_OF_SCOPE_RESPONSE["response"]}
        yield {"type": "metadata", "confidence": OUT_OF_SCOPE_RESPONSE["confidence"], "sources": OUT_OF_SCOPE_RESPONSE["sources"]}
        return

    faq_match = find_faq_match(original_query, db)
    if faq_match is not None:
        yield {"type": "content", "delta": faq_match["answer"]}
        yield {"type": "metadata", "confidence": faq_match["score"], "sources": [f"faq:{faq_match['id']}"]}
        return

    seed_entity_ids = extract_query_entities(search_query, db)
    chunks = retrieve_context(search_query, db, seed_entity_ids=seed_entity_ids, limit=settings.MAX_CHUNKS_RETRIEVED)

    if not chunks:
        yield {"type": "content", "delta": NO_CONTEXT_RESPONSE["response"]}
        yield {"type": "metadata", "confidence": NO_CONTEXT_RESPONSE["confidence"], "sources": NO_CONTEXT_RESPONSE["sources"]}
        return

    import json
    context = "\n\n".join(
        f"[SOURCE: {chunk['title']}]\n[METADATA: {json.dumps(chunk['metadata'])}]\n{chunk['content']}"
        for chunk in chunks
    )

    graph_facts = get_graph_context_string(seed_entity_ids, db)
    if graph_facts:
        logger.info(f"  [KG Context] Injecting {len(graph_facts.splitlines()) - 1} graph facts into LLM context")
        context = graph_facts + "\n\n" + context

    # Stream final response tokens
    for event in generate_answer_stream(original_query, context):
        if event["type"] == "metadata" and not event.get("sources"):
            event["sources"] = [f"doc:{chunk['id']}" for chunk in chunks]
        yield event