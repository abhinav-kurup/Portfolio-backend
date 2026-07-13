from __future__ import annotations

from app.core.logging import setup_logging
from typing import Any, Generator
from app.clients.llms import llm_client
from app.models.chat import ChatResponse
from app.services.prompts import SYSTEM_PROMPT

logger = setup_logging()


def condense_query(query: str, history: list[Any] = None) -> str:
    """Rephrase the query based on history to make it standalone for retrieval."""
    from app.services.prompts import CONDENSE_PROMPT
    
    standalone_query = llm_client.raw_chat(
        system_prompt=CONDENSE_PROMPT,
        user_prompt=f"Follow-up question: {query}",
        history=history or []
    )
    
    logger.info("Condensed query: %s", standalone_query)
    return standalone_query



def generate_answer(query: str, context: str) -> ChatResponse:
    """Generate structured answer from retrieved context (history handled at condense step)."""
    try:
        from app.services.prompts import build_chat_prompt
        response = llm_client.chat(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=build_chat_prompt(query, context),
        )

        return ChatResponse(
            response=response.response,
            confidence=response.confidence,
            metadata=response.metadata,
            sources=response.sources,
            # follow_ups=response.metadata.get("follow_ups", []),
            # in_scope=True,
        )

    except Exception as exc:
        logger.exception("LLM generation failed: %s", exc)

        return ChatResponse(
            response="I don't have enough verified context to answer that confidently.",
            confidence=0.0,
            sources=[],
            # follow_ups=[
            #     "What backend technologies does Abhinav use?",
            #     "What projects has Abhinav built?",
            # ],
            # in_scope=False,
        )


def parse_stream(token_generator: Generator[str, None, None]) -> Generator[dict[str, Any], None, None]:
    """State-machine parser to process LLM token stream and yield response and metadata events."""
    buffer = ""
    yielded_idx = 0
    state = "RESPONSE"  # RESPONSE, CONFIDENCE, SOURCES
    has_stripped_header = False
    
    confidence_buffer = ""
    sources_buffer = ""
    
    for token in token_generator:
        buffer += token
        
        if state == "RESPONSE":
            # Check if we hit the transition to CONFIDENCE
            if "[CONFIDENCE]" in buffer:
                parts = buffer.split("[CONFIDENCE]")
                response_part = parts[0]
                
                # Yield the rest of response, stripping header if not done yet
                if not has_stripped_header:
                    if response_part.strip().startswith("[RESPONSE]"):
                        response_part_clean = response_part.replace("[RESPONSE]", "", 1).lstrip()
                        unyielded = response_part_clean
                    else:
                        unyielded = response_part
                    has_stripped_header = True
                else:
                    unyielded = response_part[yielded_idx:]
                
                if unyielded:
                    yield {"type": "content", "delta": unyielded}
                yielded_idx = len(response_part)
                
                state = "CONFIDENCE"
                confidence_buffer += parts[1]
            else:
                # Safely yield tokens, avoiding yielding partial "[CONFIDENCE]"
                potential_tag = "[CONFIDENCE]"
                safe_len = len(buffer)
                for i in range(1, len(potential_tag)):
                    suffix = potential_tag[:i]
                    if buffer.endswith(suffix):
                        safe_len = len(buffer) - i
                        break
                
                if not has_stripped_header:
                    temp_buf = buffer[:safe_len]
                    if temp_buf.startswith("[RESPONSE]"):
                        unyielded = temp_buf[len("[RESPONSE]"):].lstrip()
                        has_stripped_header = True
                        yielded_idx = safe_len
                    elif len("[RESPONSE]") > len(temp_buf) and "[RESPONSE]".startswith(temp_buf):
                        # it's a partial prefix of "[RESPONSE]"
                        unyielded = ""
                    else:
                        unyielded = temp_buf
                        has_stripped_header = True
                        yielded_idx = safe_len
                else:
                    unyielded = buffer[yielded_idx:safe_len]
                    yielded_idx = safe_len
                
                if unyielded:
                    yield {"type": "content", "delta": unyielded}
                    
        elif state == "CONFIDENCE":
            confidence_buffer += token
            if "[SOURCES]" in confidence_buffer:
                parts = confidence_buffer.split("[SOURCES]")
                state = "SOURCES"
                sources_buffer += parts[1]
            
        elif state == "SOURCES":
            sources_buffer += token

    # Flush any remaining response if we never transitioned
    if state == "RESPONSE":
        if not has_stripped_header:
            if buffer.strip().startswith("[RESPONSE]"):
                unyielded = buffer.replace("[RESPONSE]", "", 1).lstrip()
            else:
                unyielded = buffer
        else:
            unyielded = buffer[yielded_idx:]
        if unyielded:
            yield {"type": "content", "delta": unyielded}
            
    # Parse final metadata
    conf = 0.0
    try:
        conf_str = confidence_buffer.strip().replace("[CONFIDENCE]", "").replace("[SOURCES]", "")
        import re
        match = re.search(r"\d+(\.\d+)?", conf_str)
        if match:
            conf = float(match.group(0))
    except Exception:
        pass
        
    sources = []
    if sources_buffer:
        sources_str = sources_buffer.strip().replace("[SOURCES]", "")
        sources = [s.strip() for s in sources_str.split(",") if s.strip()]
        
    yield {"type": "metadata", "confidence": conf, "sources": sources}


def generate_answer_stream(query: str, context: str) -> Generator[dict[str, Any], None, None]:
    """Generate structured answer chunks and metadata in a stream from retrieved context."""
    try:
        from app.services.prompts import build_chat_prompt
        
        # Modify system prompt to request raw format
        streaming_system_prompt = (
            SYSTEM_PROMPT 
            + "\n\nYou MUST format your output exactly as follows:\n"
            + "[RESPONSE]\n"
            + "<your actual response text here>\n"
            + "[CONFIDENCE]\n"
            + "<a single confidence score between 0.0 and 1.0>\n"
            + "[SOURCES]\n"
            + "<comma-separated list of document titles used as sources, or empty list>"
        )
        
        token_stream = llm_client.chat_stream(
            system_prompt=streaming_system_prompt,
            user_prompt=build_chat_prompt(query, context),
        )
        
        yield from parse_stream(token_stream)
        
    except Exception as exc:
        logger.exception("LLM generation stream failed: %s", exc)
        yield {"type": "content", "delta": "I don't have enough verified context to answer that confidently."}
        yield {"type": "metadata", "confidence": 0.0, "sources": []}