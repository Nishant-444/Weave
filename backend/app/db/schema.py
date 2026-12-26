import logging
from app.core.database import db
from app.db.sql_roles import ensure_roles

logger = logging.getLogger("uvicorn.error")

SCHEMA_SQL = """
-- 1. Enable pgvector and uuid extensions
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 2. Collections table. Everything else gets its owner through its collection.
CREATE TABLE IF NOT EXISTS collections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    description TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Added separately so that existing databases get them too. A collection without an owner is seen by nobody.
ALTER TABLE collections ADD COLUMN IF NOT EXISTS owner_id TEXT;
ALTER TABLE collections DROP CONSTRAINT IF EXISTS collections_name_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_collections_owner_name ON collections(owner_id, LOWER(name));

-- 3. Documents table
CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    collection_id UUID NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    type TEXT NOT NULL, -- 'pdf' or 'csv'
    status TEXT NOT NULL DEFAULT 'processing', -- 'processing', 'completed', 'failed'
    total_pages INT DEFAULT 0, -- For PDF: page count; For CSV: row count
    file_size INT DEFAULT 0,
    error TEXT,
    uploaded_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_documents_id_collection UNIQUE (id, collection_id)
);

-- 4. Document full text by page (for Section 3.5 Full-Text rendering)
-- Composite foreign key guarantees page.collection_id strictly matches document.collection_id
CREATE TABLE IF NOT EXISTS document_pages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL,
    collection_id UUID NOT NULL,
    page_num INT NOT NULL,
    text TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_doc_page UNIQUE (document_id, page_num),
    CONSTRAINT fk_document_pages_document FOREIGN KEY (document_id, collection_id) 
        REFERENCES documents(id, collection_id) ON DELETE CASCADE
);

-- 5. Chunks table with 384-dim pgvector column (for PDF chunks & CSV row-to-text vectors)
-- Composite foreign key guarantees chunks.collection_id strictly matches parent document.collection_id,
-- preventing cross-tenant data leakage at the database constraint level while maintaining fast unjoined vector search.
CREATE TABLE IF NOT EXISTS chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL,
    collection_id UUID NOT NULL,
    source_file TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'pdf', -- 'pdf' or 'csv_row'
    page_num INT NOT NULL, -- For PDF: 1-indexed page; For CSV: 1-indexed row number
    char_offset INT NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    embedding vector(384),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT fk_chunks_document FOREIGN KEY (document_id, collection_id) 
        REFERENCES documents(id, collection_id) ON DELETE CASCADE
);

-- Keyword search column, added separately so that existing databases get it too
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS search_vector tsvector
    GENERATED ALWAYS AS (to_tsvector('english', content)) STORED;

-- 6. CSV Tables registry (tracks dynamically created SQL tables per CSV for SQL Aggregation path)
CREATE TABLE IF NOT EXISTS csv_tables (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL UNIQUE,
    collection_id UUID NOT NULL,
    table_name TEXT NOT NULL UNIQUE,
    row_count INT NOT NULL DEFAULT 0,
    column_definitions JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT fk_csv_tables_document FOREIGN KEY (document_id, collection_id) 
        REFERENCES documents(id, collection_id) ON DELETE CASCADE
);

-- 7. Insights (key metrics shown as dashboard cards, each linked to its source)
CREATE TABLE IF NOT EXISTS insights (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL,
    collection_id UUID NOT NULL,
    position INT NOT NULL,
    metric TEXT NOT NULL,
    value TEXT NOT NULL,
    type TEXT NOT NULL, -- 'pdf' or 'sql_query'
    page_num INT,
    snippet TEXT NOT NULL,
    sql_query TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT fk_insights_document FOREIGN KEY (document_id, collection_id)
        REFERENCES documents(id, collection_id) ON DELETE CASCADE
);

-- 8. Counts per day for the limits in core/usage.py. They replace usage_daily.
DROP TABLE IF EXISTS usage_daily;
CREATE TABLE IF NOT EXISTS usage_counts (
    day DATE NOT NULL,
    key TEXT NOT NULL, -- 'ai', 'ai_guest', 'guest_uploads' or 'questions:<owner id>'
    count INT NOT NULL,
    PRIMARY KEY (day, key)
);

-- 9. Saved chats. A question and its answer have the same created_at, so only position gives their order.
CREATE TABLE IF NOT EXISTS messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    position BIGINT GENERATED ALWAYS AS IDENTITY,
    collection_id UUID NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    owner_id TEXT NOT NULL,
    role TEXT NOT NULL, -- 'user' or 'assistant'
    content TEXT NOT NULL,
    route TEXT, -- 'semantic' or 'sql'
    route_reason TEXT,
    searched_for TEXT,
    citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 10. People trying Weave without an account. They own collections and messages as 'guest_<id>'.
CREATE TABLE IF NOT EXISTS guests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    token_hash TEXT NOT NULL UNIQUE, -- SHA-256. The token itself is only in the guest's browser.
    questions_used INT NOT NULL DEFAULT 0,
    uploads_used INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    claimed_by TEXT, -- the user who signed up and got the guest's data
    claimed_collection UUID -- the chat they got
);
ALTER TABLE guests ADD COLUMN IF NOT EXISTS claimed_collection UUID;

-- 11. Indexes for performance

CREATE INDEX IF NOT EXISTS idx_documents_collection_id ON documents(collection_id);
CREATE INDEX IF NOT EXISTS idx_doc_pages_doc_page ON document_pages(document_id, page_num);
CREATE INDEX IF NOT EXISTS idx_chunks_collection_id ON chunks(collection_id);
CREATE INDEX IF NOT EXISTS idx_chunks_document_id ON chunks(document_id);
CREATE INDEX IF NOT EXISTS idx_chunks_search_vector ON chunks USING gin(search_vector);
CREATE INDEX IF NOT EXISTS idx_csv_tables_doc ON csv_tables(document_id);
CREATE INDEX IF NOT EXISTS idx_csv_tables_col ON csv_tables(collection_id);
CREATE INDEX IF NOT EXISTS idx_insights_col ON insights(collection_id);
CREATE INDEX IF NOT EXISTS idx_insights_doc ON insights(document_id);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(collection_id, owner_id, position);

CREATE INDEX IF NOT EXISTS idx_messages_owner ON messages(owner_id);

-- 12. HNSW Cosine vector index on chunks
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw 
ON chunks USING hnsw (embedding vector_cosine_ops);
"""


async def init_schema() -> None:
    """Create or update the database tables. Safe to run again."""
    logger.info("Initializing database schema and pgvector tables...")
    try:
        await db.execute(SCHEMA_SQL)
        logger.info("Database schema initialized successfully.")
    except Exception as e:
        logger.error(f"Error initializing database schema: {e}")
        raise e

    await ensure_roles()

