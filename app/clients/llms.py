import random
import litellm
from typing import Any, Generator, List
from app.core.config import settings
from app.core.logging import setup_logging
from app.models.chat import ChatResponse

logger = setup_logging()


class LLMClient:
    def __init__(self):
        # Weights for model routing
        self.chat_weights = {
            "groq": 0.9,
            "gemini": 0.1
        }

    def _get_model_params(self, provider: str):
        """Returns the litellm model name, api_key, and base model parameters."""
        if provider == "groq":
            return {
                "model": f"groq/{settings.PRIMARY_LLM_MODEL}",
                "api_key": settings.GROK_API_KEY,
                "max_tokens": settings.PRIMARY_LLM_MAX_TOKENS,
            }
        else:
            return {
                "model": f"gemini/{settings.FALLBACK_LLM_MODEL}",
                "api_key": settings.GEMINI_API_KEY,
                "max_tokens": settings.FALLBACK_LLM_MAX_TOKENS,
            }

    def chat(self, system_prompt: str, user_prompt: str, history: List[Any] = None) -> ChatResponse:
        """Weighted random selection of models for the structured final answer using LiteLLM."""
        messages = [
            {"role": "system", "content": system_prompt}
        ]
        if history:
            for msg in history:
                messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": user_prompt})

        providers = list(self.chat_weights.keys())
        probabilities = list(self.chat_weights.values())
        chosen_provider = random.choices(providers, weights=probabilities, k=1)[0]
        logger.info(f"Final answer using provider: {chosen_provider}")

        params = self._get_model_params(chosen_provider)

        try:
            response = litellm.completion(
                model=params["model"],
                messages=messages,
                response_format=ChatResponse,
                api_key=params["api_key"],
                max_tokens=params["max_tokens"],
                temperature=0.3,
                timeout=30,
            )
            content_str = response.choices[0].message.content
            return ChatResponse.model_validate_json(content_str)
        except Exception as e:
            logger.error(f"Chat failed with {chosen_provider}: {e}")
            fallback_provider = "gemini" if chosen_provider == "groq" else "groq"
            try:
                logger.info(f"Retrying with fallback provider: {fallback_provider}")
                fallback_params = self._get_model_params(fallback_provider)
                response = litellm.completion(
                    model=fallback_params["model"],
                    messages=messages,
                    response_format=ChatResponse,
                    api_key=fallback_params["api_key"],
                    max_tokens=fallback_params["max_tokens"],
                    temperature=0.3,
                    timeout=30,
                )
                content_str = response.choices[0].message.content
                return ChatResponse.model_validate_json(content_str)
            except Exception as e2:
                logger.error(f"Fallback failed: {e2}")
                return ChatResponse(
                    response="Sorry, I am having trouble connecting to the LLM right now.",
                    confidence=0.0,
                    metadata={},
                    sources=[]
                )

    def chat_stream(self, system_prompt: str, user_prompt: str, history: List[Any] = None) -> Generator[str, None, None]:
        """Weighted random selection of models for a streaming response using LiteLLM."""
        messages = [
            {"role": "system", "content": system_prompt}
        ]
        if history:
            for msg in history:
                messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": user_prompt})

        providers = list(self.chat_weights.keys())
        probabilities = list(self.chat_weights.values())
        chosen_provider = random.choices(providers, weights=probabilities, k=1)[0]
        logger.info(f"Final answer stream using provider: {chosen_provider}")

        params = self._get_model_params(chosen_provider)

        try:
            response = litellm.completion(
                model=params["model"],
                messages=messages,
                api_key=params["api_key"],
                max_tokens=params["max_tokens"],
                temperature=0.3,
                timeout=30,
                stream=True
            )
            for chunk in response:
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
        except Exception as e:
            logger.error(f"Chat stream failed with {chosen_provider}: {e}")
            fallback_provider = "gemini" if chosen_provider == "groq" else "groq"
            try:
                logger.info(f"Retrying stream with fallback provider: {fallback_provider}")
                fallback_params = self._get_model_params(fallback_provider)
                response = litellm.completion(
                    model=fallback_params["model"],
                    messages=messages,
                    api_key=fallback_params["api_key"],
                    max_tokens=fallback_params["max_tokens"],
                    temperature=0.3,
                    timeout=30,
                    stream=True
                )
                for chunk in response:
                    delta = chunk.choices[0].delta.content
                    if delta:
                        yield delta
            except Exception as e2:
                logger.error(f"Fallback stream failed: {e2}")
                yield "[RESPONSE]\nSorry, I am having trouble connecting to the LLM right now.\n[CONFIDENCE]\n0.0\n[SOURCES]\n"

    def raw_chat(self, system_prompt: str, user_prompt: str, history: List[Any] = None) -> str:
        """Fixed Groq usage for internal tasks (condensing) using LiteLLM."""
        logger.info("Raw chat using fixed Groq and LiteLLM")
        
        messages = [
            {"role": "system", "content": system_prompt}
        ]
        if history:
            for msg in history:
                messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": user_prompt})
        
        try:
            response = litellm.completion(
                model="groq/llama-3.1-8b-instant",
                messages=messages,
                api_key=settings.GROK_API_KEY,
                temperature=0.1,
                max_tokens=128
            )
            return response.choices[0].message.content
        except Exception as e:
            logger.error(f"Raw chat failed: {e}")
            return user_prompt


llm_client = LLMClient()
