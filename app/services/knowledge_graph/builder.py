from __future__ import annotations

import json
from sqlite3 import Connection
from app.core.logging import setup_logging

logger = setup_logging()


def index_document_graph(doc_id: int, db: Connection, cleanup_orphans: bool = True) -> None:
    """
    Builds the knowledge graph relations deterministically from the document's metadata.
    Does not use LLM calls.
    """
    # 1. Fetch document title, type and metadata
    row = db.execute(
        "SELECT title, doc_type, metadata FROM documents WHERE id = ?", [doc_id]
    ).fetchone()
    
    if not row:
        logger.warning(f"Could not find document with id {doc_id} to index graph.")
        return

    title = row["title"]
    doc_type = row["doc_type"].upper()  # 'PROJECT', 'SKILL', etc.
    
    try:
        metadata = json.loads(row["metadata"]) if row["metadata"] else {}
    except Exception as e:
        logger.error(f"Failed to parse metadata JSON for doc {doc_id}: {e}")
        metadata = {}

    # 2. Clean existing entities and relations for this document to support clean updates
    db.execute("DELETE FROM kg_relations WHERE doc_id = ?", [doc_id])
    db.execute("DELETE FROM kg_entities WHERE doc_id = ?", [doc_id])

    # 3. Create the seed/source entity (the project or document itself)
    cursor = db.execute(
        """
        INSERT INTO kg_entities (name, type, doc_id)
        VALUES (?, ?, ?)
        RETURNING id
        """,
        [title, doc_type, doc_id],
    )
    seed_row = cursor.fetchone()
    if not seed_row:
        logger.error(f"Failed to insert source entity {title} for doc {doc_id}")
        return
        
    seed_entity_id = seed_row["id"]

    # Define mappings of metadata list keys to entity types and relationship predicates
    mappings = [
        ("technologies", "TECHNOLOGY", "uses"),
        ("concepts", "CONCEPT", "involves"),
        ("skills", "SKILL", "demonstrates"),
        ("domains", "DOMAIN", "belongs_to"),
    ]

    entity_count = 0
    relation_count = 0

    # 4. Deterministically populate entities and relations from metadata fields
    for meta_key, entity_type, predicate in mappings:
        items = metadata.get(meta_key, [])
        if not isinstance(items, list):
            if isinstance(items, str) and items.strip():
                items = [items]
            else:
                items = []

        for item in items:
            name = item.strip()
            if not name:
                continue

            # Lookup or insert global entity
            row = db.execute(
                "SELECT id FROM kg_entities WHERE name = ? AND type = ? AND doc_id IS NULL",
                [name, entity_type]
            ).fetchone()
            
            if row:
                target_entity_id = row["id"]
            else:
                try:
                    target_cursor = db.execute(
                        """
                        INSERT INTO kg_entities (name, type, doc_id)
                        VALUES (?, ?, NULL)
                        ON CONFLICT(name, type) WHERE doc_id IS NULL DO UPDATE SET type = excluded.type
                        RETURNING id
                        """,
                        [name, entity_type]
                    )
                    target_row = target_cursor.fetchone()
                    if target_row:
                        target_entity_id = target_row["id"]
                    else:
                        continue
                except Exception as e:
                    # In case of any concurrent conflict, fallback to lookup
                    row = db.execute(
                        "SELECT id FROM kg_entities WHERE name = ? AND type = ? AND doc_id IS NULL",
                        [name, entity_type]
                    ).fetchone()
                    if row:
                        target_entity_id = row["id"]
                    else:
                        logger.error(f"Failed to upsert global entity {name} ({entity_type}): {e}")
                        continue

            entity_count += 1

            # Insert relationship link
            db.execute(
                """
                INSERT OR IGNORE INTO kg_relations (subject_id, predicate, object_id, doc_id)
                VALUES (?, ?, ?, ?)
                """,
                [seed_entity_id, predicate, target_entity_id, doc_id],
            )
            relation_count += 1

    # 5. Clean up any orphaned global entities (doc_id IS NULL)
    if cleanup_orphans:
        db.execute(
            """
            DELETE FROM kg_entities
            WHERE doc_id IS NULL
              AND id NOT IN (SELECT subject_id FROM kg_relations)
              AND id NOT IN (SELECT object_id FROM kg_relations)
            """
        )

    db.commit()
    logger.info(
        f"Indexed deterministic graph for doc {doc_id} ('{title}'): "
        f"{entity_count} entities, {relation_count} relations"
    )
