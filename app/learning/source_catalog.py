"""Saved source membership projections used independently of source syncing."""

import sqlite3


def explicit_docx_source(connection, source_id):
    """A confirmed standalone Docx owns its sync even while listed in a Wiki."""
    try:
        return connection.execute("SELECT 1 FROM source s JOIN source_provenance p ON p.source_id=s.id "
                                  "WHERE s.id=? AND p.origin='explicit' AND INSTR(s.wiki_url,'/docx/')>0",
                                  (source_id,)).fetchone() is not None
    except sqlite3.OperationalError as error:
        # Migration replay and old-schema checks can read a v16 database.
        if 'no such table: source_provenance' not in str(error):
            raise
        return False



def source_prefix(connection, source_id):
    if explicit_docx_source(connection, source_id):
        return ''
    row = connection.execute("SELECT path FROM source_tree_member WHERE source_id=? AND status='active' ORDER BY root_source_id,path LIMIT 1", (source_id,)).fetchone()
    return row[0] if row else ''
