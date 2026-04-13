import uuid

from django.conf import settings
from django.db import models


class ReviewScope(models.TextChoices):
    MERGE_REQUEST = "mr", "Merge Request"
    BRANCH = "branch", "Branch"


class ReviewTaskStatus(models.TextChoices):
    PENDING = "pending", "待处理"
    RUNNING = "running", "执行中"
    SUCCEEDED = "succeeded", "成功"
    FAILED = "failed", "失败"
    CANCELED = "canceled", "已取消"


class ReviewStage(models.TextChoices):
    QUEUED = "queued", "已入队"
    PREPARE = "prepare", "准备仓库"
    INDEX = "index", "构建全仓索引"
    CALLGRAPH = "callgraph", "生成调用链"
    LLM = "llm", "大模型检视"
    OUTPUT = "output", "输出结果"
    DONE = "done", "完成"


class ArtifactType(models.TextChoices):
    DIFF = "diff", "Diff"
    CALLGRAPH = "callgraph", "Callgraph"
    MODEL_RAW = "model_raw", "Model Raw Response"
    EXPORT = "export", "Export"
    SNAPSHOT = "snapshot", "Snapshot"


class ReviewIssueStatus(models.TextChoices):
    UNCONFIRMED = "暂未确认", "暂未确认"
    FUNCTIONAL = "功能问题", "功能问题"
    CODING = "编码问题", "编码问题"
    PERFORMANCE = "性能问题", "性能问题"
    OTHER = "其他问题", "其他问题"
    NOT_AN_ISSUE = "非问题", "非问题"


class SnapshotStatus(models.TextChoices):
    PENDING = "pending", "待构建"
    BUILDING = "building", "构建中"
    READY = "ready", "可用"
    FAILED = "failed", "失败"


class RulePack(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    version = models.CharField(max_length=32, default="v1")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.name} ({self.version})"


class RuleItem(models.Model):
    rule_pack = models.ForeignKey(RulePack, on_delete=models.CASCADE, related_name="items")
    rule_id = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    language = models.CharField(max_length=32, default="*")
    system_prompt = models.TextField()
    prompt_template = models.TextField()
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("rule_pack", "rule_id")

    def __str__(self) -> str:
        return f"{self.rule_pack.name}:{self.rule_id}"


class Repository(models.Model):
    repo_url = models.URLField(max_length=512, unique=True)
    project_key = models.CharField(max_length=128)
    scm_platform = models.CharField(max_length=32, default="codearts")
    is_active = models.BooleanField(default=True)
    default_branch = models.CharField(max_length=255, default="main")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["project_key", "repo_url"]

    def __str__(self) -> str:
        return f"{self.project_key}:{self.repo_url}"


class RepositorySnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    repository = models.ForeignKey(Repository, on_delete=models.CASCADE, related_name="snapshots")
    scope = models.CharField(max_length=16, choices=ReviewScope.choices)
    source_branch = models.CharField(max_length=255)
    target_branch = models.CharField(max_length=255, blank=True)
    commit_sha = models.CharField(max_length=128)
    base_commit_sha = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=16, choices=SnapshotStatus.choices, default=SnapshotStatus.PENDING)
    file_count = models.PositiveIntegerField(default=0)
    symbol_count = models.PositiveIntegerField(default=0)
    edge_count = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["repository", "scope", "source_branch", "target_branch", "commit_sha"],
                name="uniq_snapshot_repo_scope_ref_commit",
            )
        ]

    def __str__(self) -> str:
        return f"{self.repository.project_key}:{self.source_branch}@{self.commit_sha[:12]}"


class SourceFileIndex(models.Model):
    snapshot = models.ForeignKey(RepositorySnapshot, on_delete=models.CASCADE, related_name="files")
    file_path = models.CharField(max_length=512)
    language = models.CharField(max_length=32)
    checksum = models.CharField(max_length=64)
    line_count = models.PositiveIntegerField(default=0)
    symbol_count = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["file_path"]
        unique_together = ("snapshot", "file_path")

    def __str__(self) -> str:
        return f"{self.snapshot_id}:{self.file_path}"


class SymbolIndex(models.Model):
    snapshot = models.ForeignKey(RepositorySnapshot, on_delete=models.CASCADE, related_name="symbols")
    source_file = models.ForeignKey(SourceFileIndex, on_delete=models.CASCADE, related_name="symbols")
    parent_symbol = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="children",
    )
    symbol_key = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    qualified_name = models.CharField(max_length=512)
    symbol_type = models.CharField(max_length=32)
    signature = models.CharField(max_length=512, blank=True)
    start_line = models.PositiveIntegerField(default=1)
    end_line = models.PositiveIntegerField(default=1)
    code_snippet = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source_file__file_path", "start_line", "qualified_name"]
        unique_together = ("snapshot", "symbol_key")

    def __str__(self) -> str:
        return self.qualified_name


class CallEdge(models.Model):
    snapshot = models.ForeignKey(RepositorySnapshot, on_delete=models.CASCADE, related_name="call_edges")
    source_file = models.ForeignKey(SourceFileIndex, on_delete=models.CASCADE, related_name="call_edges")
    caller_symbol = models.ForeignKey(
        SymbolIndex,
        on_delete=models.CASCADE,
        related_name="outgoing_calls",
        null=True,
        blank=True,
    )
    callee_symbol = models.ForeignKey(
        SymbolIndex,
        on_delete=models.SET_NULL,
        related_name="incoming_calls",
        null=True,
        blank=True,
    )
    caller_name = models.CharField(max_length=512, blank=True)
    callee_name = models.CharField(max_length=512)
    line_number = models.PositiveIntegerField(default=1)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source_file__file_path", "line_number", "callee_name"]


class ReferenceEdge(models.Model):
    snapshot = models.ForeignKey(RepositorySnapshot, on_delete=models.CASCADE, related_name="reference_edges")
    source_file = models.ForeignKey(SourceFileIndex, on_delete=models.CASCADE, related_name="reference_edges")
    source_symbol = models.ForeignKey(
        SymbolIndex,
        on_delete=models.CASCADE,
        related_name="references",
        null=True,
        blank=True,
    )
    reference_type = models.CharField(max_length=32)
    target_name = models.CharField(max_length=512)
    line_number = models.PositiveIntegerField(default=1)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source_file__file_path", "line_number", "target_name"]


class ReviewRequest(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    scope = models.CharField(max_length=16, choices=ReviewScope.choices, default=ReviewScope.MERGE_REQUEST)
    repository = models.ForeignKey(
        Repository,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="review_requests",
    )
    repo_url = models.URLField(max_length=512)
    project_key = models.CharField(max_length=128)
    mr_id = models.PositiveIntegerField(null=True, blank=True)
    source_branch = models.CharField(max_length=255)
    target_branch = models.CharField(max_length=255)
    target_commit = models.CharField(max_length=128, blank=True)
    write_back = models.BooleanField(default=True)
    export_excel = models.BooleanField(default=False)
    metadata = models.JSONField(default=dict, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="review_requests",
    )
    rule_pack = models.ForeignKey(RulePack, on_delete=models.SET_NULL, null=True, blank=True, related_name="requests")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        if self.scope == ReviewScope.BRANCH:
            return f"{self.project_key}:{self.source_branch}"
        return f"{self.project_key}#{self.mr_id or self.public_id}"


class ReviewTask(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review_request = models.ForeignKey(ReviewRequest, on_delete=models.CASCADE, related_name="tasks")
    snapshot = models.ForeignKey(
        RepositorySnapshot,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="review_tasks",
    )
    status = models.CharField(max_length=16, choices=ReviewTaskStatus.choices, default=ReviewTaskStatus.PENDING)
    stage = models.CharField(max_length=16, choices=ReviewStage.choices, default=ReviewStage.QUEUED)
    priority = models.PositiveIntegerField(default=100)
    attempts = models.PositiveIntegerField(default=0)
    celery_task_id = models.CharField(max_length=128, blank=True)
    worker_name = models.CharField(max_length=128, blank=True)
    progress_message = models.CharField(max_length=255, blank=True)
    failure_reason = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "-created_at"]

    def __str__(self) -> str:
        return f"{self.id} {self.status}"


class ReviewArtifact(models.Model):
    review_task = models.ForeignKey(ReviewTask, on_delete=models.CASCADE, related_name="artifacts")
    artifact_type = models.CharField(max_length=32, choices=ArtifactType.choices)
    file_path = models.CharField(max_length=512, blank=True)
    content = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class BaseReviewResult(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review_request = models.ForeignKey(ReviewRequest, on_delete=models.CASCADE, related_name="+")
    review_task = models.ForeignKey(ReviewTask, on_delete=models.CASCADE, related_name="+")
    snapshot = models.ForeignKey(RepositorySnapshot, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    rule_item = models.ForeignKey(RuleItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    repo_url = models.URLField(max_length=512)
    project_key = models.CharField(max_length=128)
    target_commit = models.CharField(max_length=128, blank=True)
    language = models.CharField(max_length=32)
    file_path = models.CharField(max_length=512)
    start_line = models.PositiveIntegerField(default=1)
    end_line = models.PositiveIntegerField(default=1)
    function_name = models.CharField(max_length=255, default="GlobalScope")
    code_snippet = models.TextField()
    issue_detail = models.TextField()
    suggestion = models.TextField()
    justification = models.TextField()
    status = models.CharField(
        max_length=32,
        choices=ReviewIssueStatus.choices,
        default=ReviewIssueStatus.UNCONFIRMED,
    )
    dedupe_key = models.CharField(max_length=64, unique=True)
    normalized_snippet_hash = models.CharField(max_length=64)
    request_payload_hash = models.CharField(max_length=64, blank=True)
    hit_count = models.PositiveIntegerField(default=1)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ["file_path", "start_line", "function_name"]


class ReviewResultMR(BaseReviewResult):
    mr_id = models.PositiveIntegerField()
    external_comment_id = models.CharField(max_length=128, blank=True)
    external_issue_id = models.CharField(max_length=128, blank=True)


class ReviewResultBranch(BaseReviewResult):
    branch_name = models.CharField(max_length=255)
    baseline_branch = models.CharField(max_length=255, blank=True)
    review_mode = models.CharField(max_length=32, default="delta")


class ResultReply(models.Model):
    mr_result = models.ForeignKey(
        ReviewResultMR,
        on_delete=models.CASCADE,
        related_name="replies",
        null=True,
        blank=True,
    )
    branch_result = models.ForeignKey(
        ReviewResultBranch,
        on_delete=models.CASCADE,
        related_name="replies",
        null=True,
        blank=True,
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    content = models.TextField()
    action_type = models.CharField(max_length=32, default="reply")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=(
                    (models.Q(mr_result__isnull=False) & models.Q(branch_result__isnull=True))
                    | (models.Q(mr_result__isnull=True) & models.Q(branch_result__isnull=False))
                ),
                name="result_reply_exactly_one_target",
            )
        ]

    @property
    def review_result(self):
        return self.mr_result or self.branch_result
