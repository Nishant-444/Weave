import asyncio
import json
import logging
from typing import AsyncGenerator
from fastapi import APIRouter, Depends, HTTPException, status
from sse_starlette.sse import EventSourceResponse

from app.core.auth import Caller, current_caller
from app.core.config import get_settings
from app.core.ownership import get_collection
from app.core.usage import LimitReached, claim_question, counting_for, release, return_question
from app.models.chat import ChatRequest, RoutingDecision
from app.services.chat_history import recent_history, save_exchange
from app.services.citations import cited_only
from app.services.query_router import route_query
from app.services.semantic_engine import stream_semantic_rag
from app.services.sql_engine import stream_sql_aggregation

logger = logging.getLogger("uvicorn.error")
router = APIRouter(tags=["chat"])

FAILURE_MESSAGE = "Something went wrong while answering. Please try again."
SAVE_TIMEOUT_SECONDS = 10
running_saves: set[asyncio.Task] = set()  # asyncio itself does not keep a running task alive


async def try_to_save(*exchange) -> bool:
    """Save a question and its answer, and return whether that worked."""
    try:
        await asyncio.wait_for(save_exchange(*exchange), SAVE_TIMEOUT_SECONDS)
        return True
    except Exception as e:
        logger.error(f"Error while saving an answer: {e!r}")
        return False


@router.post("/chat", summary="Stream chat response with deterministic citations (SSE)")
async def chat_endpoint(payload: ChatRequest, caller: Caller = Depends(current_caller)):
    """
    POST /chat (PRD Sections 3.2, 3.3, 4, 5):
    1. Query Router determines 'semantic' vs 'sql' path, and rewrites a follow-up into a full question.
    2. 'semantic' path performs pgvector top-k retrieval + Gemini response with grounded citations.
    3. 'sql' path translates question to SQL against typed PostgreSQL tables + computes exact aggregations.
    4. Streams tokens, routing events, and final deterministic citation metadata via SSE.
    5. Saves the question with its finished answer. "saved" in the last event says whether that worked.
    """
    query = payload.query.strip()
    if not query:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Query cannot be empty.",
        )

    # The evaluation sends its own conversations, which must not mix with saved ones
    uses_own_history = payload.history is not None and bool(get_settings().local_user_id)

    reservation = None
    try:
        # Before counting, so that a wrong ID uses nothing
        collection_id = (await get_collection(payload.collection_id, caller))["id"]
        history = payload.history if uses_own_history else await recent_history(collection_id, caller.owner_id)
        reservation = await claim_question(caller)
        # 1. Routing classification
        with counting_for(caller, reservation):
            routing_decision: RoutingDecision = await route_query(query, collection_id, history)
    except (HTTPException, LimitReached):
        raise
    except Exception as e:
        logger.error(f"Error before answering query: {e}")
        if reservation:
            release(reservation)
            await return_question(caller)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=FAILURE_MESSAGE)
    standalone_query = routing_decision.standalone_query
    logger.info(f"Query '{query}' (searched as '{standalone_query}') routed to '{routing_decision.route}' ({routing_decision.reason})")

    async def sse_stream_generator():
        # Event 1: Emit routing decision
        yield {
            "event": "routing",
            "data": json.dumps({
                "route": routing_decision.route,
                "reason": routing_decision.reason,
                "standalone_query": standalone_query,
            }),
        }

        try:
            # Set again here, because the answer is read by another task than the one above
            with counting_for(caller, reservation):
                # Select engine path (retrieval and SQL generation can fail before any token)
                if routing_decision.route == "sql":
                    token_stream, citations = await stream_sql_aggregation(standalone_query, collection_id)
                else:
                    token_stream, citations = await stream_semantic_rag(standalone_query, collection_id)

                # Event 2: Stream tokens as they arrive from LLM
                answer = ""
                async for token in token_stream:
                    answer += token
                    yield {
                        "event": "token",
                        "data": json.dumps({"token": token}),
                    }
                if not answer.strip():
                    raise RuntimeError("the AI gave an empty answer")
        except Exception as e:
            # Closing the page is not an Exception, so it does not give the question back
            logger.error(f"Error while answering query: {e}")
            await return_question(caller)
            yield {
                "event": "error",
                "data": json.dumps({"error": FAILURE_MESSAGE}),
            }
            return
        finally:
            release(reservation)

        # Retrieval returns more chunks than the answer uses, so only send the cited ones.
        # Every SQL citation is a table that was queried, so those are all sent.
        if routing_decision.route == "semantic":
            citations = cited_only(answer, citations)

        # A task of its own, so that closing the page now does not lose a finished answer
        save = None
        if not uses_own_history:
            save = asyncio.create_task(
                try_to_save(collection_id, caller.owner_id, query, answer, routing_decision, citations)
            )
            running_saves.add(save)
            save.add_done_callback(running_saves.discard)

        # Event 3: Emit mechanically-attached citations
        yield {
            "event": "citations",
            "data": json.dumps({
                "citations": [c.model_dump() for c in citations]
            }),
        }

        saved = await asyncio.shield(save) if save else False

        # Event 4: Stream done
        yield {
            "event": "done",
            "data": json.dumps({
                "status": "completed",
                "route": routing_decision.route,
                "saved": saved,
            }),
        }

    return EventSourceResponse(sse_stream_generator())
