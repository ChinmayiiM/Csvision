"""Domain enumerations for workspaces, users, projects, memberships, datasets, and Phase 4."""

from __future__ import annotations

from enum import StrEnum


class WorkspaceStatus(StrEnum):
    """Lifecycle status of a tenant workspace."""

    ACTIVE = "active"
    SUSPENDED = "suspended"


class UserStatus(StrEnum):
    """Lifecycle status of a user identity record."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"


class WorkspaceRole(StrEnum):
    """Workspace-level membership roles."""

    OWNER = "OWNER"
    MEMBER = "MEMBER"


class MembershipStatus(StrEnum):
    """Status of a workspace or project membership."""

    ACTIVE = "active"
    SUSPENDED = "suspended"


class ProjectStatus(StrEnum):
    """Lifecycle status of an analytics project."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class ProjectRole(StrEnum):
    """Project-level RBAC roles."""

    ADMIN = "ADMIN"
    EDITOR = "EDITOR"
    VIEWER = "VIEWER"


class DatasetStatus(StrEnum):
    """Lifecycle status of a logical dataset."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class VersionProcessingStatus(StrEnum):
    """Processing lifecycle status of a specific dataset version."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class VersionLifecycleStatus(StrEnum):
    """Governance lifecycle state of a dataset version."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    READY = "READY"
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    FAILED = "FAILED"
    ARCHIVED = "ARCHIVED"


class LifecycleEventType(StrEnum):
    """Audit event categories recorded during dataset & version lifecycle operations."""

    DATASET_CREATED = "DATASET_CREATED"
    VERSION_UPLOADED = "VERSION_UPLOADED"
    VERSION_PROMOTED = "VERSION_PROMOTED"
    VERSION_ROLLED_BACK = "VERSION_ROLLED_BACK"
    VERSION_ARCHIVED = "VERSION_ARCHIVED"
    DATASET_ARCHIVED = "DATASET_ARCHIVED"
    DATASET_RESTORED = "DATASET_RESTORED"
    DATASET_DELETION_BLOCKED = "DATASET_DELETION_BLOCKED"
    DATASET_DELETED = "DATASET_DELETED"
    DRAFT_SOURCE_REBOUND = "DRAFT_SOURCE_REBOUND"


class JobStatus(StrEnum):
    """Execution status of a dataset ingestion/processing job."""

    PENDING = "PENDING"
    UPLOADING = "UPLOADING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ProfileStatus(StrEnum):
    """Execution status of a dataset version profile."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class CleaningRunStatus(StrEnum):
    """Execution status of a non-destructive cleaning run."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class QualitySeverity(StrEnum):
    """Severity levels for detected data quality issues."""

    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class AnalysisType(StrEnum):
    """Supported deterministic analytical execution modes."""

    AUTO_DISCOVERY = "auto_discovery"
    NUMERIC_SUMMARY = "numeric_summary"
    CATEGORICAL_SUMMARY = "categorical_summary"
    GROUPED_AGGREGATION = "grouped_aggregation"
    TIME_TREND = "time_trend"
    CORRELATION = "correlation"
    DISTRIBUTION = "distribution"
    OUTLIER_ANALYSIS = "outlier_analysis"
    RELATIONSHIP_DISCOVERY = "relationship_discovery"


class AnalysisStatus(StrEnum):
    """Execution lifecycle status of a persisted DatasetAnalysis."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class DashboardStatus(StrEnum):
    """Publication lifecycle status of a Dashboard."""

    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


class WidgetType(StrEnum):
    """Supported high-level dashboard widget categories."""

    KPI = "kpi"
    TABLE = "table"
    CHART = "chart"
    QUALITY = "quality"
    TEXT = "text"


class ChartType(StrEnum):
    """Supported chart visualizations for CHART widgets."""

    BAR = "bar"
    LINE = "line"
    AREA = "area"
    PIE = "pie"
    DONUT = "donut"
    HISTOGRAM = "histogram"
    SCATTER = "scatter"
    HEATMAP = "heatmap"


class ExportFormat(StrEnum):
    """Supported export file formats."""

    CSV = "csv"
    XLSX = "xlsx"
    PDF = "pdf"


class ExportJobStatus(StrEnum):
    """Execution and retention lifecycle states for export jobs."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ExportSourceType(StrEnum):
    """Categorizes the domain source rendered by an export job."""

    DATASET_RAW = "dataset_raw"
    DATASET_ROWS = "dataset_rows"
    DATASET_ANALYTICS = "dataset_analytics"
    DASHBOARD = "dashboard"


class DashboardShareStatus(StrEnum):
    """Capability-based share-link lifecycle states."""

    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class ReportAuditEventType(StrEnum):
    """Append-only audit events covering exports, artifacts, and dashboard shares."""

    DATASET_EXPORT_REQUESTED = "DATASET_EXPORT_REQUESTED"
    DATASET_EXPORT_COMPLETED = "DATASET_EXPORT_COMPLETED"
    DATASET_EXPORT_FAILED = "DATASET_EXPORT_FAILED"
    DASHBOARD_EXPORT_REQUESTED = "DASHBOARD_EXPORT_REQUESTED"
    DASHBOARD_EXPORT_COMPLETED = "DASHBOARD_EXPORT_COMPLETED"
    DASHBOARD_EXPORT_FAILED = "DASHBOARD_EXPORT_FAILED"
    EXPORT_ARTIFACT_DOWNLOADED = "EXPORT_ARTIFACT_DOWNLOADED"
    EXPORT_JOB_CANCELLED = "EXPORT_JOB_CANCELLED"
    EXPORT_ARTIFACT_EXPIRED = "EXPORT_ARTIFACT_EXPIRED"
    SHARE_CREATED = "SHARE_CREATED"
    SHARE_ACCESSED = "SHARE_ACCESSED"
    SHARE_REVOKED = "SHARE_REVOKED"
    SHARE_EXPIRED = "SHARE_EXPIRED"
    SHARE_ACCESS_DENIED = "SHARE_ACCESS_DENIED"


class TaskType(StrEnum):
    """Classifies team tasks between general operational work and analytics-linked work."""

    GENERAL = "GENERAL"
    ANALYTICS = "ANALYTICS"


class TaskPriority(StrEnum):
    """Task urgency levels."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    URGENT = "URGENT"


class TaskStatus(StrEnum):
    """Controlled workflow states for team and analytics tasks."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class TaskResourceType(StrEnum):
    """Platform resource types attachable to analytics-linked tasks."""

    DATASET = "DATASET"
    DATASET_VERSION = "DATASET_VERSION"
    DASHBOARD = "DASHBOARD"
    REPORT = "REPORT"


class TaskEventType(StrEnum):
    """Append-only audit and activity event categories for tasks."""

    TASK_CREATED = "TASK_CREATED"
    TASK_UPDATED = "TASK_UPDATED"
    TASK_ASSIGNED = "TASK_ASSIGNED"
    TASK_PRIORITY_CHANGED = "TASK_PRIORITY_CHANGED"
    TASK_DEADLINE_CHANGED = "TASK_DEADLINE_CHANGED"
    TASK_STATUS_CHANGED = "TASK_STATUS_CHANGED"
    TASK_SUBMITTED = "TASK_SUBMITTED"
    TASK_APPROVED = "TASK_APPROVED"
    TASK_REJECTED = "TASK_REJECTED"
    TASK_CANCELLED = "TASK_CANCELLED"
    COMMENT_ADDED = "COMMENT_ADDED"
    COMMENT_UPDATED = "COMMENT_UPDATED"


class NotificationType(StrEnum):
    """In-app notification categories triggered by task lifecycle and reminder events."""

    TASK_ASSIGNED = "TASK_ASSIGNED"
    TASK_REASSIGNED = "TASK_REASSIGNED"
    TASK_UNASSIGNED = "TASK_UNASSIGNED"
    TASK_SUBMITTED = "TASK_SUBMITTED"
    TASK_APPROVED = "TASK_APPROVED"
    TASK_REJECTED = "TASK_REJECTED"
    TASK_COMMENT_ADDED = "TASK_COMMENT_ADDED"
    TASK_DEADLINE_CHANGED = "TASK_DEADLINE_CHANGED"
    TASK_CANCELLED = "TASK_CANCELLED"
    TASK_DUE_SOON = "TASK_DUE_SOON"
    TASK_OVERDUE = "TASK_OVERDUE"
    ADMIN_MESSAGE = "ADMIN_MESSAGE"


class AuthTokenPurpose(StrEnum):
    """Single-use authentication token workflows."""

    ACTIVATION = "activation"
    INVITATION = "invitation"
    PASSWORD_RESET = "password_reset"  # noqa: S105
