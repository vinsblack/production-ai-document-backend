import uuid

from fastapi import APIRouter

from app.api.dependencies import PrincipalDep, SessionDep
from app.core.exceptions import JobNotFoundError
from app.repositories.jobs import JobRepository
from app.schemas.job import JobRead

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobRead)
async def get_job(
    job_id: uuid.UUID, session: SessionDep, _principal: PrincipalDep
) -> JobRead:
    job = await JobRepository(session).get(job_id)
    if job is None:
        raise JobNotFoundError()
    return JobRead.model_validate(job)
