import json
import logging
import re
from typing import Any, AsyncGenerator, Dict, List, Tuple
from uuid import UUID

from app.core.database import db
from app.db.sql_roles import role_name
from app.models.chat import Citation
from app.llm import generate_llm_text, stream_llm_response
from app.services.sql_guard import SqlNotAllowed, guard_select

logger = logging.getLogger("uvicorn.error")

REFUSED_MESSAGE = (
    "I could not calculate the answer, because this question needs a query that Weave does not allow. "
    "Try asking about the columns of your CSV files."
)


def extract_sql(raw: str) -> str:
    """Remove the Markdown code fence an LLM may put around its SQL."""
    cleaned = re.sub(r"^```(?:sql)?", "", raw.strip(), flags=re.IGNORECASE)
    return re.sub(r"```$", "", cleaned).strip()


async def stream_sql_aggregation(
    query: str,
    collection_id: UUID,
) -> Tuple[AsyncGenerator[str, None], List[Citation]]:
    """
    Execute SQL Aggregation Path (PRD Section 3.3):
    1. Resolve CSV table schemas registered in active collection.
    2. Generate typed PostgreSQL SQL query with Gemini -> Groq fallback.
    3. Check the query only reads this collection's CSV tables, then run it read-only.
    4. Stream explanation using real computed numbers (no hallucinated math).
    5. Attach one deterministic citation per CSV table queried.
    """
    # 1. Fetch available CSV tables
    table_rows = await db.fetch_all(
        """
        SELECT 
            t.table_name,
            t.document_id,
            t.column_definitions,
            d.filename
        FROM csv_tables t
        JOIN documents d ON d.id = t.document_id
        WHERE t.collection_id = $1
        ORDER BY t.created_at;
        """,
        collection_id,
    )

    if not table_rows:
        async def no_tables_stream():
            yield "No CSV tables found in this collection for tabular SQL queries."
        return no_tables_stream(), []

    # 2. Build Schema context for Text-to-SQL
    schema_descriptions = []
    for r in table_rows:
        cols = r["column_definitions"]
        if isinstance(cols, str):
            cols = json.loads(cols)
        cols_text = "\n  ".join([
            f'"{c["name"]}" {c["data_type"]} -- Original CSV Header: "{c["original_name"]}"'
            for c in cols
        ])
        schema_descriptions.append(
            f'Table: "{r["table_name"]}" (Source file: {r["filename"]}):\n  {cols_text}'
        )

    all_schemas_str = "\n\n".join(schema_descriptions)

    # 3. Text-to-SQL generation prompt
    sql_prompt = f"""
You are a PostgreSQL expert writing accurate SQL queries for tabular data analysis.
Given the table schema(s) and user question, write a single valid PostgreSQL SELECT query to compute the answer.

Database Schemas:
{all_schemas_str}

RULES:
1. Output ONLY the raw SQL query. Do not wrap in markdown quotes.
2. Quote table names and column names properly (e.g. SELECT "company_name", AVG("total_revenue_m") FROM "csv_doc_...").
3. Use ROUND() for numeric calculations when appropriate (e.g. ROUND(AVG("total_revenue_m"), 2)).
4. Use standard aggregations: SUM, AVG, COUNT, MIN, MAX, GROUP BY, ORDER BY, LIMIT.
5. When filtering text/string columns (e.g., company names, regions, industry groups), ALWAYS use ILIKE '%<keyword>%' (e.g. "company_name" ILIKE '%Apex Systems%') to handle case variations and suffixes (Inc., Corp, Ltd.).
6. Only generate read-only SELECT queries.
7. Use WITH only at the start of a query, never inside a subquery.
8. "The month after X" or "the year before X" is that single period, so compare with =, not with > or <. "After X" and "since X" alone are every later period.

User Question:
"{query}"
"""

    allowed_tables = {r["table_name"] for r in table_rows}
    role = role_name(collection_id)
    raw_sql = await generate_llm_text(sql_prompt)
    try:
        clean_sql, used_tables = guard_select(extract_sql(raw_sql), allowed_tables)
    except SqlNotAllowed as e:
        # An answer and not a failure, which would give the question back although it used the AI
        logger.warning(f"Refused SQL for query '{query}': {e}")

        async def refused_stream():
            yield REFUSED_MESSAGE
        return refused_stream(), []
    logger.info(f"Generated SQL for query '{query}':\n{clean_sql}")

    # 4. Execute SQL query on PostgreSQL
    sql_results: List[Dict[str, Any]] = []
    execution_error: str = ""
    try:
        sql_results = await db.fetch_all_readonly(clean_sql, role)
    except Exception as e:
        execution_error = str(e)
        logger.warning(f"Initial SQL execution error: {execution_error}. Attempting 1-shot repair...")

        # 1-shot repair attempt
        repair_prompt = f"""
The following PostgreSQL query produced an error:
Query:
{clean_sql}

Error:
{execution_error}

Database Schemas:
{all_schemas_str}

User Question:
"{query}"

Please output a corrected, working PostgreSQL SELECT query only. Use WITH only at the start of the query.
"""
        # Outside the try, so that an LLM outage is reported as an error and not as an answer
        repaired_sql_raw = await generate_llm_text(repair_prompt)
        try:
            clean_sql, used_tables = guard_select(extract_sql(repaired_sql_raw), allowed_tables)
            sql_results = await db.fetch_all_readonly(clean_sql, role)
            execution_error = ""
        except Exception as retry_err:
            execution_error = str(retry_err)
            logger.error(f"SQL repair attempt also failed: {execution_error}")

    if execution_error:
        async def error_stream():
            yield f"I could not calculate the answer, because this SQL query did not run:\n`{clean_sql}`"
        return error_stream(), []

    # 5. Build one deterministic citation per CSV table queried
    formatted_results_json = json.dumps(sql_results[:50], default=str)

    used_rows = [r for r in table_rows if r["table_name"] in used_tables]
    citations = [
        Citation(
            id=idx,
            document_id=str(r["document_id"]),
            source_file=r["filename"],
            type="sql_query",
            page_num=None,
            char_offset=None,
            snippet=f"Computed from PostgreSQL table '{r['table_name']}'. The query returned {len(sql_results)} row(s).",
            sql_query=clean_sql,
        )
        for idx, r in enumerate(used_rows, start=1)
    ]
    sources_text = "\n".join(f"[{c.id}] {c.source_file}" for c in citations)

    # 6. Stream formatted natural-language response with real computed numbers
    answer_prompt = f"""
You are Weave, a precise data analyst assistant.
The user asked a tabular aggregation question. We executed a real PostgreSQL query to compute exact mathematical results.

User Question:
"{query}"

Executed SQL Query:
```sql
{clean_sql}
```

Real Query Results ({len(sql_results)} rows):
{formatted_results_json}

Sources:
{sources_text}

INSTRUCTIONS:
1. Answer the user's question clearly and concisely using the EXACT numbers from the query results.
2. Present the data using clean markdown tables or bullet points where helpful.
3. Cite the numbered sources above for the data you use, like [1].
4. Do not invent or alter any computed numbers.
"""

    stream = stream_llm_response(answer_prompt)
    return stream, citations
