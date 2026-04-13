from django.contrib import admin

from apps.reviews.models import (
    CallEdge,
    ReferenceEdge,
    Repository,
    RepositorySnapshot,
    ResultReply,
    ReviewArtifact,
    ReviewRequest,
    ReviewResultBranch,
    ReviewResultMR,
    ReviewTask,
    RuleItem,
    RulePack,
    SourceFileIndex,
    SymbolIndex,
)


@admin.register(RulePack)
class RulePackAdmin(admin.ModelAdmin):
    list_display = ("name", "version", "is_active", "updated_at")
    search_fields = ("name", "description")


@admin.register(RuleItem)
class RuleItemAdmin(admin.ModelAdmin):
    list_display = ("rule_id", "name", "language", "enabled", "rule_pack")
    list_filter = ("language", "enabled", "rule_pack")
    search_fields = ("rule_id", "name")


@admin.register(Repository)
class RepositoryAdmin(admin.ModelAdmin):
    list_display = ("project_key", "repo_url", "scm_platform", "default_branch", "is_active")
    search_fields = ("project_key", "repo_url")


@admin.register(RepositorySnapshot)
class RepositorySnapshotAdmin(admin.ModelAdmin):
    list_display = ("repository", "scope", "source_branch", "commit_sha", "status", "file_count", "symbol_count")
    list_filter = ("scope", "status")
    search_fields = ("repository__project_key", "source_branch", "commit_sha")


@admin.register(SourceFileIndex)
class SourceFileIndexAdmin(admin.ModelAdmin):
    list_display = ("snapshot", "file_path", "language", "symbol_count", "line_count")
    list_filter = ("language",)
    search_fields = ("file_path",)


@admin.register(SymbolIndex)
class SymbolIndexAdmin(admin.ModelAdmin):
    list_display = ("qualified_name", "symbol_type", "source_file", "start_line", "end_line")
    list_filter = ("symbol_type", "source_file__language")
    search_fields = ("qualified_name", "name", "source_file__file_path")


@admin.register(CallEdge)
class CallEdgeAdmin(admin.ModelAdmin):
    list_display = ("snapshot", "caller_name", "callee_name", "line_number", "source_file")
    search_fields = ("caller_name", "callee_name", "source_file__file_path")


@admin.register(ReferenceEdge)
class ReferenceEdgeAdmin(admin.ModelAdmin):
    list_display = ("snapshot", "reference_type", "target_name", "line_number", "source_file")
    list_filter = ("reference_type",)
    search_fields = ("target_name", "source_file__file_path")


@admin.register(ReviewRequest)
class ReviewRequestAdmin(admin.ModelAdmin):
    list_display = ("public_id", "scope", "project_key", "mr_id", "source_branch", "target_branch", "created_at")
    search_fields = ("project_key", "repo_url", "source_branch", "target_branch")


@admin.register(ReviewTask)
class ReviewTaskAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "stage", "priority", "attempts", "snapshot", "created_at")
    list_filter = ("status", "stage")


@admin.register(ReviewArtifact)
class ReviewArtifactAdmin(admin.ModelAdmin):
    list_display = ("review_task", "artifact_type", "file_path", "created_at")
    list_filter = ("artifact_type",)


@admin.register(ReviewResultMR)
class ReviewResultMRAdmin(admin.ModelAdmin):
    list_display = ("project_key", "mr_id", "rule_item", "file_path", "function_name", "status", "hit_count")
    list_filter = ("language", "status", "rule_item")
    search_fields = ("project_key", "file_path", "function_name", "issue_detail")


@admin.register(ReviewResultBranch)
class ReviewResultBranchAdmin(admin.ModelAdmin):
    list_display = ("project_key", "branch_name", "rule_item", "file_path", "function_name", "status", "hit_count")
    list_filter = ("language", "status", "rule_item")
    search_fields = ("project_key", "branch_name", "file_path", "function_name", "issue_detail")


@admin.register(ResultReply)
class ResultReplyAdmin(admin.ModelAdmin):
    list_display = ("review_result", "user", "action_type", "created_at")
