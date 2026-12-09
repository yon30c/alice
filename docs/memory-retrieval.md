# Mem0 hybrid retrieval

Alice keeps Mem0 OSS 2.2.1, Ollama, PostgreSQL + pgvector, and the existing SQLite history store. The project-owned adapter changes only how lexical text is normalized and how search candidates are combined.

## Retrieval flow

1. Embed the original query with the configured Ollama embedder.
2. Run pgvector semantic search and PostgreSQL full-text keyword search independently.
3. Merge candidates by memory ID, preserving the payload returned by either path.
4. Apply the semantic threshold only to vector-only candidates. A keyword match can independently qualify even when it was absent from semantic results or its semantic score is below the threshold.
5. Rank the union with reciprocal-rank fusion (RRF), then apply the optional Mem0 entity boost when entity extraction is available. If entity extraction fails because the optional spaCy model is absent or unavailable, retrieval continues without the boost.
6. Return the same Mem0 memory shape, including original text and metadata.

PostgreSQL's current `keyword_search` uses `to_tsvector('simple')`, `plainto_tsquery('simple')`, and `ts_rank_cd`. This is PostgreSQL full-text ranking, not the Okapi BM25 algorithm. Its raw score distribution is not comparable to vector similarity and is not suitable for Mem0's BM25 sigmoid normalization. RRF combines the two ranked lists without pretending those scores share a scale.

## Spanish and English lexical handling

The same Unicode-aware normalizer is used for memory creation, memory updates, search queries, and reindexing:

- Unicode NFKC normalization and case folding.
- Tokenization on Unicode word boundaries.
- Preservation of accents and letters from Spanish and English.
- No English-only stemming, stopword removal, or model download.

This is language-neutral token matching, not morphological lemmatization. Semantic embeddings continue to handle paraphrases and conceptual similarity; PostgreSQL FTS provides a complementary exact-term signal.

Mem0's optional spaCy entity extraction may use an already-installed `en_core_web_sm` model. Alice never downloads that model at runtime. If spaCy or the model is absent, Alice skips the optional entity boost and continues with semantic and lexical retrieval. The lexical search path does not depend on spaCy.

## Existing memory payloads

Mem0 stores the searchable lexical representation in `payload.text_lemmatized`. Older rows may contain English lemmas or a different normalization, so the field must be rebuilt once from the original `payload.data` text.

Run `scripts/reindex_mem0_lexical.py` with the same private `MEM0_DATABASE_URL` used by Alice:

- Default mode is read-only and reports how many rows need updating.
- Back up the Mem0 PostgreSQL database before applying changes.
- Use `--apply` only after reviewing the dry-run count.
- The utility updates only `payload.text_lemmatized` in `public.alice_memories`. It does not modify memory IDs, vectors, original text, other metadata, or SQLite history.

The existing GIN expression index on `to_tsvector('simple', payload->>'text_lemmatized')` remains valid and is maintained by PostgreSQL as payload rows are updated. No schema migration or vector re-embedding is required.

## Compatibility and validation

`pyproject.toml` pins `mem0ai==2.2.1` because the adapter extends its `AsyncMemory` search method and replaces helpers imported by that version. Review `alice/memory.py` against upstream Mem0 internals before changing the dependency pin.

Repository unit coverage is in `tests/test_memory_retrieval.py`. The user runs tests and host validation on Debian. After reindexing, verify:
- Spanish and English exact-term recall.
- A keyword-only match that does not appear in vector results.
- A semantic-only paraphrase.
- Entity extraction failure falls back without interrupting retrieval.
- Memory add/update paths without spaCy installed.
- Service stability and memory persistence after restart.

Repository implementation is not evidence that the Debian service has been updated or validated.
