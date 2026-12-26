from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID
from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000, description="User question or query")
    collection_id: str = Field(..., description="Collection UUID")
    history: Optional[List[ChatMessage]] = Field(default=None, max_length=6, description="Earlier messages, used only with LOCAL_USER_ID. Otherwise the saved chat is used.")


class Citation(BaseModel):
    id: int = Field(..., description="1-indexed citation number matching [1], [2] in the text response")
    document_id: str
    source_file: str
    type: Literal["pdf", "csv_row", "sql_query"]
    page_num: Optional[int] = Field(default=None, description="1-indexed page number for PDF or row number for CSV")
    char_offset: Optional[int] = Field(default=None, description="Character offset in source document")
    snippet: str = Field(..., description="Exact context snippet used for citation")
    sql_query: Optional[str] = Field(default=None, description="Executed SQL query if routed to SQL aggregation")


class RoutingDecision(BaseModel):
    route: Literal["semantic", "sql"]
    reason: str
    standalone_query: str = Field(..., description="The question to answer, with follow-ups rewritten to stand alone")
    target_tables: List[str] = Field(default_factory=list)


class SavedMessage(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    route: Optional[Literal["semantic", "sql"]] = None
    route_reason: Optional[str] = None
    searched_for: Optional[str] = Field(default=None, description="The rewritten question, when it differs from what was typed")
    citations: List[Citation] = Field(default_factory=list)
    created_at: datetime


class ChatStreamEvent(BaseModel):
    event: Literal["routing", "token", "citations", "error", "done"]
    data: Any
