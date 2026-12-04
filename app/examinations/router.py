from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.composition import ExaminationServiceDep
from app.core.deps import ClientIp, require_action
from app.core.rbac import Action
from app.examinations.schemas import ExaminationRead, ExamResultIn, StressTestIn
from app.models.user import User

router = APIRouter(prefix="/examinations", tags=["examinations"])

PathId = Annotated[int, Path(ge=1, le=2**31 - 1)]
ResultViewer = Annotated[User, Depends(require_action(Action.EXAM_RESULT_VIEW))]
ResultWriter = Annotated[User, Depends(require_action(Action.EXAM_RESULT_WRITE))]
StressTestWriter = Annotated[User, Depends(require_action(Action.STRESS_TEST_WRITE))]


@router.get("/{exam_id}", response_model=ExaminationRead)
async def get_exam(
    exam_id: PathId, service: ExaminationServiceDep, ip: ClientIp, actor: ResultViewer
) -> ExaminationRead:
    return await service.get(exam_id, actor, ip)


@router.post("/result", response_model=ExaminationRead)
async def submit_result(
    data: ExamResultIn, service: ExaminationServiceDep, ip: ClientIp, actor: ResultWriter
) -> ExaminationRead:
    return await service.submit_result(data, actor, ip)


@router.post("/stress-test", response_model=ExaminationRead)
async def submit_stress_test(
    data: StressTestIn, service: ExaminationServiceDep, ip: ClientIp, actor: StressTestWriter
) -> ExaminationRead:
    return await service.submit_stress_test(data, actor, ip)
