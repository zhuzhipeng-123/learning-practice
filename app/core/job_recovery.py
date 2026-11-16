"""Resident startup interruption, without loading or dispatching workflow code."""
from datetime import UTC, datetime

from app.storage.transactions import transaction

UNAVAILABLE = '模块不可用，未恢复执行；原请求与已保存内容保留'


def _message(previous, message):
    return (previous if message in (previous or '') else message + ('\n先前记录：' + previous if previous else ''))


def interrupt_model_jobs(connection):
    from app.core.plugin_runtime import runtime_for
    registry = runtime_for(connection)
    with transaction(connection):
        for row in connection.execute("SELECT id,error FROM model_job WHERE status='running'").fetchall():
            connection.execute("UPDATE model_job SET status='failed',error=? WHERE id=?",
                               (_message(row['error'], '服务重启中断了模型请求，请按原请求重试；已保存的回答仍保留'), row['id']))
        for row in connection.execute("SELECT id,owner_plugin_id,purpose FROM model_job WHERE status!='complete'").fetchall():
            if (not registry or row['owner_plugin_id'] not in registry.effective
                    or row['purpose'] not in registry.model_tasks):
                previous = connection.execute('SELECT error FROM model_job WHERE id=?', (row['id'],)).fetchone()[0]
                diagnostic = UNAVAILABLE if row['owner_plugin_id'] else '未知模型purpose或任务归属，' + UNAVAILABLE
                connection.execute("UPDATE model_job SET status='failed',error=? WHERE id=?",
                                   (_message(previous, diagnostic), row['id']))


def recover_interrupted_alignment_runs(connection, message='服务重启中断了本轮对齐，请按原请求继续'):
    """Only startup releases durable source claims; status reads remain inert."""
    with transaction(connection):
        rows = connection.execute("SELECT id,error FROM alignment_run WHERE status IN ('queued','running')").fetchall()
        for row in rows:
            connection.execute("UPDATE alignment_run SET status='recoverable',finished_at=NULL,error=? WHERE id=?",
                               (_message(row['error'], message), row['id']))
        return len(rows)


def interrupt_free_batches(connection, message='服务重启中断了这批练习，可以按原设置重试。'):
    with transaction(connection):
        rows = connection.execute("SELECT id,error FROM free_practice_batch WHERE status IN ('queued','running')").fetchall()
        for row in rows:
            connection.execute("UPDATE free_practice_batch SET status='interrupted',error=?,updated_at=? WHERE id=?",
                               (_message(row['error'], message), datetime.now(UTC).isoformat(), row['id']))


def interrupt_theory_designs(connection):
    with transaction(connection):
        connection.execute(
            "UPDATE theory_task_design SET status='interrupted',error_code='interrupted',"
            "error_message='服务重启中断了题意整理，可按原请求继续',updated_at=? "
            "WHERE status IN ('queued','running')", (datetime.now(UTC).isoformat(),),
        )


def recover_startup_jobs(connection):
    from app.core.plugin_runtime import runtime_for
    registry = runtime_for(connection)
    enabled = set(registry.effective) if registry else set()
    interrupt_model_jobs(connection)
    interrupt_theory_designs(connection)
    recover_interrupted_alignment_runs(connection, UNAVAILABLE if 'sources' not in enabled else
                                       '服务重启中断了本轮对齐，请按原请求继续')
    interrupt_free_batches(connection, UNAVAILABLE if 'free_practice' not in enabled else
                           '服务重启中断了这批练习，可以按原设置重试。')
    with transaction(connection):
        for row in connection.execute("SELECT id,error FROM sync_run WHERE status='running'").fetchall():
            connection.execute("UPDATE sync_run SET status='interrupted',finished_at=?,error=? WHERE id=?",
                               (datetime.now(UTC).isoformat(), _message(row['error'], UNAVAILABLE if 'sources' not in enabled
                                else '服务重启中断了读取'), row['id']))
