# scripts/rebuild_index.py

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

import json
from app.db.connection import get_connection
from app.clients.embeddings import embeddings_client
from app.utils.similarity import serialize_vector

def rebuild_vectors(conn):
    print("Rebuilding vector index...")

    conn.execute("DELETE FROM doc_vec")

    documents = conn.execute("""
        SELECT id, title, content, metadata FROM documents
    """).fetchall()

    for doc in documents:
        metadata = json.loads(doc["metadata"]) if doc["metadata"] else {}
        keywords_list = metadata.get('keywords', [])
        keywords_str = ', '.join(keywords_list) if isinstance(keywords_list, list) else str(keywords_list)
        metadata_summary = f"Project: {metadata.get('project', '')}. Stack: {', '.join(metadata.get('stack', []))}. Domain: {metadata.get('domain', '')}. Keywords: {keywords_str}."
        text_to_embed = f"Title: {doc['title']}\nContext: {metadata_summary}\nContent: {doc['content']}"

        vector = embeddings_client.embed(text_to_embed)

        conn.execute("""
            INSERT INTO doc_vec (doc_id, embedding)
            VALUES (?, ?)
        """, (doc["id"], serialize_vector(vector)))

        print(f"Re-embedded document id: {doc['id']} ('{doc['title']}')")

    print(f"Done — {len(documents)} documents re-embedded.")


if __name__ == "__main__":
    conn = get_connection()

    try:
        rebuild_vectors(conn)
        conn.commit()
        print("\nAll done.")

    except Exception as e:
        conn.rollback()
        print(f"Error: {e}")
        raise

    finally:
        conn.close()