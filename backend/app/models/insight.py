from typing import Literal, Optional
from pydantic import BaseModel, Field


class Insight(BaseModel):
    document_id: str
    source_file: str
    type: Literal["pdf", "sql_query"]
    metric: str
    value: str
    page_num: Optional[int] = Field(default=None, description="1-indexed PDF page the value appears on")
    snippet: str = Field(..., description="Source text around the value, or how it was calculated")
    sql_query: Optional[str] = Field(default=None, description="SQL that calculated a CSV value")
