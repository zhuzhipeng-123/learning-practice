"""Explicit bounded material commands and query-only previews."""
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from pydantic import Field

from app.plugins.career.api import (
    ProfileRevision,
    ReadDatabase,
    RequestKey,
    StrictRequest,
    WriteDatabase,
)
from app.plugins.career.dossier import (
    archive_claim,
    archive_evidence,
    claim_detail,
    dossier_state,
    read_jd,
    read_selected_context,
    save_claim,
    save_evidence,
    save_focus,
    save_jd,
    select_jd,
)

router=APIRouter(prefix='/api/career')
Identity=Annotated[str,Field(min_length=1,max_length=200)]


class SourceSpan(StrictRequest):
    start: int=Field(ge=0,strict=True)
    end: int=Field(ge=1,strict=True)
    quote: str=Field(min_length=1,max_length=20000)


class ClaimValues(StrictRequest):
    origin: Literal['confirmed_text','manual_addendum']='confirmed_text'
    title: str=Field(min_length=1,max_length=200)
    claim_text: str=Field(min_length=1,max_length=20000)
    source_span: SourceSpan | None=None
    contribution: str=Field(default='',max_length=4000)
    metric_definition: str=Field(default='',max_length=4000)
    evidence_state: Literal['needs_evidence','material_provided','user_confirmed']='needs_evidence'
    missing_items: str=Field(default='',max_length=4000)


class ClaimCreate(ClaimValues):
    resume_version_id: str=Field(min_length=1,max_length=200)


class ClaimUpdate(ClaimCreate):
    expected_revision: int=Field(ge=1,strict=True)


class ClaimArchive(StrictRequest):
    expected_revision: int=Field(ge=1,strict=True)
    archived: bool


class EvidenceValues(StrictRequest):
    kind: Literal['implementation','experiment','test','document','demo','explanation']='explanation'
    title: str=Field(min_length=1,max_length=200)
    excerpt: str=Field(min_length=1,max_length=12000)
    locator: str=Field(default='',max_length=1000)
    url: str=Field(default='',max_length=2000)
    commit_hash: str=Field(default='',max_length=64)
    limitations: str=Field(default='',max_length=4000)
    expected_claim_revision: int=Field(ge=1,strict=True)
    replaces_id: str | None=Field(default=None,min_length=1,max_length=200)


class EvidenceArchive(StrictRequest):
    expected_claim_revision: int=Field(ge=1,strict=True)
    archived: bool


class JDValues(ProfileRevision):
    title: str=Field(min_length=1,max_length=200)
    organization: str=Field(default='',max_length=200)
    source_url: str=Field(default='',max_length=2000)
    body_text: str=Field(min_length=1,max_length=30000)


class JDSelect(ProfileRevision):
    version_id: str | None=Field(default=None,min_length=1,max_length=200)


class FocusValues(ProfileRevision):
    directions: list[str]=Field(max_length=10)


class PreviewRequest(StrictRequest):
    resume_version_id: str=Field(min_length=1,max_length=200)
    claim_ids: list[Identity]=Field(min_length=1,max_length=3)
    evidence_ids: list[Identity]=Field(default_factory=list,max_length=10)
    jd_version_id: str | None=Field(default=None,min_length=1,max_length=200)


@router.get('/materials')
def state(database: ReadDatabase,response: Response,resume_version_id: str | None=Query(None,max_length=200),
          page: int=Query(1,ge=1),archived: bool=False,jd_page: int=Query(1,ge=1)):
    response.headers['Cache-Control']='no-store';database.execute('BEGIN')
    return dossier_state(database,resume_version_id,page=page,archived=archived,jd_page=jd_page)


@router.post('/claims')
def create(values: ClaimCreate,database: WriteDatabase,idempotency_key: RequestKey):
    return save_claim(database,values.resume_version_id,values.model_dump(exclude={'resume_version_id'}),idempotency_key)


@router.patch('/claims/{claim_id}')
def update(claim_id: str,values: ClaimUpdate,database: WriteDatabase,idempotency_key: RequestKey):
    return save_claim(database,values.resume_version_id,values.model_dump(exclude={'resume_version_id','expected_revision'}),idempotency_key,
                      claim_id=claim_id,expected_revision=values.expected_revision)


@router.post('/claims/{claim_id}/archive')
def archive(claim_id: str,values: ClaimArchive,database: WriteDatabase,idempotency_key: RequestKey):
    return archive_claim(database,claim_id,values.expected_revision,values.archived,idempotency_key)


@router.get('/claims/{claim_id}')
def detail(claim_id: str,database: ReadDatabase,response: Response,page: int=Query(1,ge=1),archived: bool=False):
    response.headers['Cache-Control']='no-store';database.execute('BEGIN')
    return claim_detail(database,claim_id,page=page,archived=archived)


@router.post('/claims/{claim_id}/evidence')
def evidence(claim_id: str,values: EvidenceValues,database: WriteDatabase,idempotency_key: RequestKey):
    return save_evidence(database,claim_id,values.expected_claim_revision,
                         values.model_dump(exclude={'expected_claim_revision','replaces_id'}),idempotency_key,replaces_id=values.replaces_id)


@router.post('/evidence/{evidence_id}/archive')
def evidence_archive(evidence_id: str,values: EvidenceArchive,database: WriteDatabase,idempotency_key: RequestKey):
    return archive_evidence(database,evidence_id,values.expected_claim_revision,values.archived,idempotency_key)


@router.post('/jd')
def jd(values: JDValues,database: WriteDatabase,idempotency_key: RequestKey):
    return save_jd(database,values.model_dump(exclude={'expected_revision'}),values.expected_revision,idempotency_key)


@router.get('/jd/{version_id}')
def jd_read(version_id: str,database: ReadDatabase,response: Response):
    response.headers['Cache-Control']='no-store'
    return read_jd(database,version_id)


@router.post('/jd-selection')
def jd_select(values: JDSelect,database: WriteDatabase,idempotency_key: RequestKey):
    return select_jd(database,values.version_id,values.expected_revision,idempotency_key)


@router.post('/focus')
def focus(values: FocusValues,database: WriteDatabase,idempotency_key: RequestKey):
    return save_focus(database,values.directions,values.expected_revision,idempotency_key)


@router.post('/materials/preview')
def preview(values: PreviewRequest,database: ReadDatabase,response: Response):
    response.headers['Cache-Control']='no-store';database.execute('BEGIN')
    return read_selected_context(database,values.resume_version_id,values.claim_ids,values.evidence_ids,values.jd_version_id)
