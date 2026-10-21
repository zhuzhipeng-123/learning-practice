"""Read saved source metadata without dispatching or importing a sync worker."""

def saved_source_status(connection):
    rows = [dict(row) for row in connection.execute(
        "SELECT s.id,s.question_type,s.last_check_at,s.last_check_success_at,s.last_complete_sync_at,s.last_error,"
        "COALESCE((SELECT summary_json FROM alignment_run WHERE source_id=s.id ORDER BY rowid DESC LIMIT 1),"
        "(SELECT summary_json FROM sync_run WHERE source_id=s.id ORDER BY rowid DESC LIMIT 1)) AS summary_json,"
        "(SELECT id FROM alignment_run WHERE source_id=s.id ORDER BY rowid DESC LIMIT 1) AS alignment_run_id,"
        "COALESCE((SELECT status FROM alignment_run WHERE source_id=s.id ORDER BY rowid DESC LIMIT 1),"
        "(SELECT status FROM sync_run WHERE source_id=s.id ORDER BY rowid DESC LIMIT 1)) AS sync_status,"
        "(SELECT COUNT(*) FROM parser_candidate WHERE source_id=s.id AND status='pending') AS pending "
        "FROM source s WHERE s.enabled=1 AND (NOT EXISTS(SELECT 1 FROM source_tree_member m WHERE m.source_id=s.id AND m.root_source_id!=s.id AND m.status='active') "
        "OR (INSTR(s.wiki_url,'/docx/')>0 AND EXISTS(SELECT 1 FROM source_provenance p WHERE p.source_id=s.id AND p.origin='explicit'))) ORDER BY s.id")]
    for row in rows:
        row['member_source_ids'] = [row['id'], *[item[0] for item in connection.execute(
            "SELECT DISTINCT m.source_id FROM source_tree_member m WHERE m.root_source_id=? "
            "AND m.source_id IS NOT NULL AND m.status='active' AND NOT EXISTS ("
            "SELECT 1 FROM source s JOIN source_provenance p ON p.source_id=s.id "
            "WHERE s.id=m.source_id AND s.id!=m.root_source_id AND p.origin='explicit' "
            "AND INSTR(s.wiki_url,'/docx/')>0)", (row['id'],))]]
        row['running'] = False
        row['recoverable'] = row['sync_status'] == 'recoverable'
    return rows
