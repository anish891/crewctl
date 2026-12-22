import os
import hashlib
import math
import re
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field
from security.secrets import get_secret
from utils.logger import get_logger

logger = get_logger("memory.vector_store")

@dataclass
class Chunk:
    id: str           # SHA256 of text content
    text: str
    source_type: str  # confluence | sharepoint | pdf | text
    source_url: str
    title: str
    metadata: Dict[str, Any] = field(default_factory=dict)

@dataclass
class SearchResult:
    chunk: Chunk
    score: float

EMBEDDING_DIM = 1536
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"

def embedder_id(model: str = DEFAULT_EMBEDDING_MODEL) -> str:
    """
    Names the method get_embedding will use. Vectors from different methods are
    not comparable, so stores keep them apart by this id.
    """
    return model if get_secret("OPENAI_API_KEY") else "local-lexical"

def get_embedding(text: str, model: str = DEFAULT_EMBEDDING_MODEL) -> List[float]:
    """
    Returns an OpenAI embedding when OPENAI_API_KEY is set. If that call fails the
    error is raised: mixing in another kind of vector would corrupt the index.
    Without a key, returns a local word-overlap vector, which finds shared words
    but not synonyms.
    """
    api_key = get_secret("OPENAI_API_KEY")
    if not api_key:
        return _lexical_embedding(text)

    import openai
    # The 3rd generation models can return the dimension the pgvector table uses
    options = {"dimensions": EMBEDDING_DIM} if model.startswith("text-embedding-3") else {}
    resp = openai.OpenAI(api_key=api_key).embeddings.create(input=[text], model=model, **options)
    return resp.data[0].embedding

def _lexical_embedding(text: str) -> List[float]:
    vector = [0.0] * EMBEDDING_DIM
    for word in re.findall(r"\w+", text.lower()):
        digest = hashlib.sha256(word.encode("utf-8")).digest()
        vector[int.from_bytes(digest[:4], "big") % EMBEDDING_DIM] += 1.0
    # Damp repeated words, then scale to unit length
    vector = [math.sqrt(x) for x in vector]
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0:
        # Cosine distance is undefined for an all-zero vector
        vector[0] = norm = 1.0
    return [x / norm for x in vector]

def _namespace(crew_id: str, model: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", f"{crew_id}_{embedder_id(model)}")

def _row_id(namespace: str, chunk: Chunk) -> str:
    """Identical text in two sources gets two rows, so each can be deleted alone."""
    return hashlib.sha256(f"{namespace}\0{chunk.source_url}\0{chunk.text}".encode("utf-8")).hexdigest()

class ChromaStore:
    """
    Local ChromaDB persistent store wrapper. Falls back to a localized
    in-memory database if chromadb client library is not installed.
    """
    def __init__(self, crew_id: str, persist_dir: str = ".chroma_db", model: str = DEFAULT_EMBEDDING_MODEL):
        self.model = model
        self.namespace = _namespace(crew_id, model)
        self.persist_dir = persist_dir
        self.collection = None
        self.in_memory_db: List[Dict[str, Any]] = []
        
        try:
            import chromadb
            client = chromadb.PersistentClient(path=self.persist_dir)
            self.collection = client.get_or_create_collection(
                name=f"crew_{self.namespace}", metadata={"hnsw:space": "cosine"}
            )
            logger.debug(f"Initialized ChromaDB persistent store collection: crew_{self.namespace}")
        except Exception as e:
            logger.warning(f"ChromaDB is not usable; the index is kept in memory only and lost on exit: {str(e)}")

    def upsert(self, chunks: List[Chunk]) -> None:
        # One batch must not contain the same id twice, e.g. repeated page footers
        unique = {_row_id(self.namespace, c): c for c in chunks}
        ids, chunks = list(unique), list(unique.values())
        if self.collection is not None:
            documents = [c.text for c in chunks]
            embeddings = [get_embedding(c.text, self.model) for c in chunks]
            metadatas = []
            for c in chunks:
                meta = {
                    "source_type": c.source_type,
                    "source_url": c.source_url,
                    "title": c.title,
                }
                for k, v in c.metadata.items():
                    if isinstance(v, (str, int, float, bool)):
                        meta[k] = v
                metadatas.append(meta)
                
            self.collection.upsert(
                ids=ids,
                documents=documents,
                embeddings=embeddings,
                metadatas=metadatas
            )
        else:
            self.in_memory_db = [x for x in self.in_memory_db if x["id"] not in unique]
            for row_id, c in unique.items():
                self.in_memory_db.append({
                    "id": row_id,
                    "chunk": c,
                    "embedding": get_embedding(c.text, self.model)
                })

    def search(self, query: str, k: int = 5) -> List[SearchResult]:
        query_vector = get_embedding(query, self.model)
        if self.collection is not None:
            try:
                res = self.collection.query(
                    query_embeddings=[query_vector],
                    n_results=k
                )
                results = []
                if res and res["ids"] and len(res["ids"][0]) > 0:
                    for i in range(len(res["ids"][0])):
                        cid = res["ids"][0][i]
                        text = res["documents"][0][i]
                        meta = res["metadatas"][0][i]
                        dist = res["distances"][0][i] if "distances" in res and res["distances"] else 0.5
                        score = max(0.0, min(1.0, 1.0 - dist))
                        
                        chunk = Chunk(
                            id=cid,
                            text=text,
                            source_type=meta.pop("source_type", "text"),
                            source_url=meta.pop("source_url", ""),
                            title=meta.pop("title", ""),
                            metadata=meta
                        )
                        results.append(SearchResult(chunk=chunk, score=score))
                return results
            except Exception as e:
                logger.error(f"ChromaDB search query failed: {str(e)}")
                return []
        else:
            # Cosine similarity brute-force over in-memory list
            results = []
            for item in self.in_memory_db:
                c = item["chunk"]
                vec = item["embedding"]
                dot_product = sum(q * v for q, v in zip(query_vector, vec))
                results.append(SearchResult(chunk=c, score=dot_product))
            results.sort(key=lambda x: x.score, reverse=True)
            return results[:k]

    def delete(self, source_id: str) -> None:
        """
        Deletes all chunks associated with a specific source path/URL.
        """
        if self.collection is not None:
            try:
                self.collection.delete(where={"source_url": source_id})
            except Exception as e:
                logger.error(f"ChromaDB delete failed: {str(e)}")
        else:
            self.in_memory_db = [x for x in self.in_memory_db if x["chunk"].source_url != source_id]

class PGVectorStore:
    """
    PostgreSQL with pgvector extension store.
    Namespaced per crew_id and falls back to ChromaStore if PostgreSQL connection fails.
    """
    def __init__(self, crew_id: str, connection_string: str = None, model: str = DEFAULT_EMBEDDING_MODEL):
        self.model = model
        self.crew_id = _namespace(crew_id, model)
        self.conn_str = connection_string or get_secret("DATABASE_URL")
        self.enabled = False
        self.conn = None
        self.cursor = None
        self.fallback_store = None
        
        try:
            if not self.conn_str:
                raise ValueError("DATABASE_URL is not set")
            import psycopg2
            self.conn = psycopg2.connect(self.conn_str)
            self.conn.autocommit = True
            self.cursor = self.conn.cursor()
            
            # Setup database schemas and vector dimension (1536 matches OpenAI text-embedding-3-small)
            self.cursor.execute("CREATE EXTENSION IF NOT EXISTS vector;")
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS crew_chunks (
                    id VARCHAR(64) PRIMARY KEY,
                    crew_id VARCHAR(100),
                    text TEXT,
                    source_type VARCHAR(50),
                    source_url TEXT,
                    title TEXT,
                    metadata JSONB,
                    embedding vector(1536)
                );
            """)
            self.enabled = True
            logger.debug(f"Connected to PGVector database. Table crew_chunks prepared.")
        except Exception as e:
            # The text of a connection error can include the connection string
            logger.warning(f"PGVector is not usable, using the local Chroma store instead: {type(e).__name__}")
            self.fallback_store = ChromaStore(crew_id=crew_id, model=model)

    def upsert(self, chunks: List[Chunk]) -> None:
        if not self.enabled:
            self.fallback_store.upsert(chunks)
            return
            
        import json
        for c in chunks:
            emb = get_embedding(c.text, self.model)
            meta_json = json.dumps(c.metadata)
            try:
                self.cursor.execute("""
                    INSERT INTO crew_chunks (id, crew_id, text, source_type, source_url, title, metadata, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        text = EXCLUDED.text,
                        source_type = EXCLUDED.source_type,
                        source_url = EXCLUDED.source_url,
                        title = EXCLUDED.title,
                        metadata = EXCLUDED.metadata,
                        embedding = EXCLUDED.embedding;
                """, (_row_id(self.crew_id, c), self.crew_id, c.text, c.source_type, c.source_url, c.title, meta_json, emb))
            except Exception as e:
                logger.error(f"PGVector upsert failed for chunk {c.id}: {str(e)}")
                raise

    def search(self, query: str, k: int = 5) -> List[SearchResult]:
        if not self.enabled:
            return self.fallback_store.search(query, k)
            
        emb = get_embedding(query, self.model)
        try:
            # <=> is cosine distance operator in pgvector
            self.cursor.execute("""
                SELECT id, text, source_type, source_url, title, metadata, (1.0 - (embedding <=> %s::vector)) as similarity
                FROM crew_chunks
                WHERE crew_id = %s
                ORDER BY embedding <=> %s::vector
                LIMIT %s;
            """, (emb, self.crew_id, emb, k))
            
            results = []
            for row in self.cursor.fetchall():
                cid, text, s_type, s_url, title, meta_val, score = row
                chunk = Chunk(
                    id=cid,
                    text=text,
                    source_type=s_type,
                    source_url=s_url,
                    title=title,
                    metadata=meta_val if isinstance(meta_val, dict) else {}
                )
                results.append(SearchResult(chunk=chunk, score=float(score)))
            return results
        except Exception as e:
            logger.error(f"PGVector search query failed: {str(e)}")
            return []

    def delete(self, source_id: str) -> None:
        if not self.enabled:
            self.fallback_store.delete(source_id)
            return
            
        try:
            self.cursor.execute("""
                DELETE FROM crew_chunks
                WHERE crew_id = %s AND source_url = %s;
            """, (self.crew_id, source_id))
        except Exception as e:
            logger.error(f"PGVector delete failed for source {source_id}: {str(e)}")
