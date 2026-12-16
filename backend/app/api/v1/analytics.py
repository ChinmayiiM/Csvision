"""Phase 5 Universal Automatic Analytics & Intelligence REST API routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import AnalysisStatus, AnalysisType
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    AutoAnalysisRequest,
    CategoricalAnalysisRequest,
    CorrelationAnalysisRequest,
    DatasetAnalysisExecutionResponse,
    DatasetAnalysisResponse,
    DatasetAnalysisResultResponse,
    DistributionAnalysisRequest,
    GroupedAggregationRequest,
    NumericAnalysisRequest,
    OutlierAnalysisRequest,
    RelationshipDiscoveryRequest,
    TrendAnalysisRequest,
)
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.services.analytics_service import AnalyticsService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

version_analytics_router = APIRouter(
    prefix="/datasets/{dataset_id}/versions/{version_id}/analytics",
    tags=["Analytics"],
)
dataset_analytics_router = APIRouter(
    prefix="/datasets/{dataset_id}/analytics",
    tags=["Analytics"],
)


@version_analytics_router.get(
    "",
    response_model=AnalyticsOverviewResponse,
    summary="Retrieve available analytical capabilities, column roles, and recent analyses",
)
def get_version_analytics_overview(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    cleaning_run_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> AnalyticsOverviewResponse:
    payload = AnalyticsService.get_overview(
        db,
        actor,
        settings,
        storage,
        dataset_id,
        version_id,
        cleaning_run_id=cleaning_run_id,
        limit=limit,
    )
    return AnalyticsOverviewResponse.model_validate(payload)


@version_analytics_router.post(
    "/auto",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Run automatic schema classification, starter summaries, and recommendations",
)
def run_auto_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: AutoAnalysisRequest = Body(default_factory=AutoAnalysisRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_auto(db, actor, settings, storage, dataset_id, version_id, payload)
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/numeric",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Compute deterministic numerical summary metrics",
)
def run_numeric_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: NumericAnalysisRequest = Body(default_factory=NumericAnalysisRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_numeric(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/categorical",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Compute bounded categorical top-N frequencies and cardinality statistics",
)
def run_categorical_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: CategoricalAnalysisRequest = Body(default_factory=CategoricalAnalysisRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_categorical(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/aggregate",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Execute validated multi-column grouped aggregations with filtering",
)
def run_grouped_aggregate_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: GroupedAggregationRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_aggregate(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/trend",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Execute date/time trend aggregations across configurable granularities",
)
def run_trend_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: TrendAnalysisRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_trend(db, actor, settings, storage, dataset_id, version_id, payload)
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/correlation",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Compute Pearson and Spearman correlation matrices across numeric columns",
)
def run_correlation_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: CorrelationAnalysisRequest = Body(default_factory=CorrelationAnalysisRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_correlation(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/distribution",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Compute numeric histogram bins or categorical distribution counts",
)
def run_distribution_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: DistributionAnalysisRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_distribution(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/outliers",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Detect numeric outliers and anomalies via IQR and Z-score methods",
)
def run_outlier_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: OutlierAnalysisRequest = Body(default_factory=OutlierAnalysisRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_outliers(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return DatasetAnalysisExecutionResponse.model_validate(res)


@version_analytics_router.post(
    "/relationships",
    response_model=DatasetAnalysisExecutionResponse,
    summary="Discover candidate statistical relationships across dataset columns",
)
def run_relationship_analytics(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: RelationshipDiscoveryRequest = Body(default_factory=RelationshipDiscoveryRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisExecutionResponse:
    res = AnalyticsService.run_relationships(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return DatasetAnalysisExecutionResponse.model_validate(res)


@dataset_analytics_router.get(
    "/history",
    response_model=PaginatedResponse[DatasetAnalysisResponse],
    summary="List persisted analytical runs for a dataset",
)
def list_dataset_analytics_history(
    dataset_id: uuid.UUID,
    source_version_id: uuid.UUID | None = Query(default=None),
    source_cleaning_run_id: uuid.UUID | None = Query(default=None),
    analysis_type: AnalysisType | None = Query(default=None),
    status_filter: AnalysisStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DatasetAnalysisResponse]:
    items, total = AnalyticsService.list_history(
        db,
        actor,
        dataset_id,
        source_version_id=source_version_id,
        source_cleaning_run_id=source_cleaning_run_id,
        analysis_type=analysis_type,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[DatasetAnalysisResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@dataset_analytics_router.get(
    "/{analysis_id}",
    response_model=DatasetAnalysisResponse,
    summary="Retrieve metadata and lineage for a specific saved analysis",
)
def get_dataset_analysis_metadata(
    dataset_id: uuid.UUID,
    analysis_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetAnalysisResponse:
    analysis = AnalyticsService.get_analysis(db, actor, dataset_id, analysis_id)
    return DatasetAnalysisResponse.model_validate(analysis)


@dataset_analytics_router.get(
    "/{analysis_id}/result",
    response_model=DatasetAnalysisResultResponse,
    summary="Retrieve completed payload result for a saved analysis",
)
def get_dataset_analysis_result(
    dataset_id: uuid.UUID,
    analysis_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetAnalysisResultResponse:
    analysis, result = AnalyticsService.get_analysis_result(
        db, actor, storage, dataset_id, analysis_id
    )
    return DatasetAnalysisResultResponse(
        analysis=DatasetAnalysisResponse.model_validate(analysis),
        result=result,
    )
