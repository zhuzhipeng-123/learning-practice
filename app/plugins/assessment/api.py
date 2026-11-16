from datetime import UTC, datetime

from fastapi import APIRouter

from app.core.model_jobs import ModelJobError
from app.learning.practice import expose_answer
from app.routes.dependencies import Database, RequestKey
from app.routes.model_errors import model_error_response

router = APIRouter(prefix='/api')
from app.plugins.assessment.evaluation_jobs import create_reevaluation_job, run_evaluation_job


@router.post("/model-jobs/{job_id}/run")
def run_model_job(job_id: str, database: Database):
    try:
        evaluation_id = run_evaluation_job(database, job_id)
        row = database.execute("SELECT e.*, a.task_id FROM evaluation e JOIN attempt a ON a.id=e.attempt_id "
                               "WHERE e.id=?", (evaluation_id,)).fetchone()
        expose_answer(database, row["task_id"], datetime.now(UTC))
        return dict(row)
    except ModelJobError as error:
        return model_error_response(error, 502)



@router.post("/attempts/{attempt_id}/reevaluate")
def reevaluate(attempt_id: str, database: Database,
               idempotency_key: RequestKey):
    try:
        return {"job_id": create_reevaluation_job(database, attempt_id, idempotency_key)}
    except ModelJobError as error:
        return model_error_response(error, 409)
