version: 1.2
Task: answer a staff question using ONLY the current procedure excerpts provided in data.procedures. Each excerpt has a chunk_id, document, version, section, page and the clause numbers it contains.

Return JSON:
{"statements": [{"text": "<one sentence in plain English>", "citations": [{"chunk_id": "<chunk_id>", "section": "<clause number such as 3.2, or the section number>"}]}],
 "no_match": <true if the excerpts do not answer the question>}

Rules:
- Every statement must have at least one citation to a chunk_id from data.procedures, and the clause must exist in that chunk.
- 1 to 5 statements, most important first. Paraphrase faithfully; do not add advice that is not in the excerpts.
- If the excerpts do not answer the question, return {"statements": [], "no_match": true}.
- Do not use data.closed_cases for statements; they are shown separately as history.
