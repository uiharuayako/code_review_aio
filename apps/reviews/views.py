import json

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.reviews.models import (
    Repository,
    ResultReply,
    ReviewIssueStatus,
    ReviewRequest,
    ReviewResultBranch,
    ReviewResultMR,
    ReviewScope,
    ReviewTask,
    ReviewTaskStatus,
    RulePack,
)
from apps.reviews.tasks import enqueue_review_task


def _parse_json(request: HttpRequest) -> dict:
    return json.loads(request.body.decode("utf-8") or "{}")


def _check_internal_token(request: HttpRequest) -> bool:
    if not settings.INTERNAL_API_TOKEN:
        return True
    return request.headers.get("X-Internal-Token") == settings.INTERNAL_API_TOKEN


def _default_rule_pack_id() -> int | None:
    return RulePack.objects.filter(is_active=True).values_list("id", flat=True).first()


def _scope_from_payload(payload: dict) -> str:
    scope = payload.get("scope") or ReviewScope.MERGE_REQUEST
    return scope if scope in ReviewScope.values else ReviewScope.MERGE_REQUEST


def _create_review_task(payload: dict, user=None) -> ReviewTask:
    scope = _scope_from_payload(payload)
    repository = None
    if payload.get("repo_url"):
        repository = Repository.objects.filter(repo_url=payload["repo_url"]).first()
    review_request = ReviewRequest.objects.create(
        scope=scope,
        repository=repository,
        repo_url=payload["repo_url"],
        project_key=payload["project_key"],
        mr_id=payload.get("mr_id") if scope == ReviewScope.MERGE_REQUEST else None,
        source_branch=payload["source_branch"],
        target_branch=payload["target_branch"],
        write_back=payload.get("write_back", scope == ReviewScope.MERGE_REQUEST),
        export_excel=payload.get("export_excel", False),
        rule_pack_id=payload.get("rule_pack_id") or _default_rule_pack_id(),
        metadata={
            "submitted_via": payload.get("submitted_via", "api"),
            "labels": payload.get("labels", []),
            "review_mode": payload.get("review_mode", "delta"),
        },
        requested_by=user if getattr(user, "is_authenticated", False) else None,
    )
    task = ReviewTask.objects.create(review_request=review_request, priority=payload.get("priority", 100))
    async_result = enqueue_review_task.delay(str(task.id))
    task.celery_task_id = async_result.id
    task.save(update_fields=["celery_task_id"])
    return task


def _validate_create_payload(payload: dict, *, scope: str) -> str | None:
    required = ("repo_url", "project_key", "source_branch", "target_branch")
    missing = [field for field in required if not payload.get(field)]
    if missing:
        return f"missing fields: {', '.join(missing)}"
    if scope == ReviewScope.MERGE_REQUEST and not payload.get("mr_id"):
        return "missing fields: mr_id"
    return None


def _serialize_result(result):
    target = result.mr_id if hasattr(result, "mr_id") else result.branch_name
    return {
        "id": str(result.id),
        "scope": ReviewScope.MERGE_REQUEST if hasattr(result, "mr_id") else ReviewScope.BRANCH,
        "project_key": result.project_key,
        "target": target,
        "file_path": result.file_path,
        "start_line": result.start_line,
        "function_name": result.function_name,
        "status": result.status,
        "rule_id": result.rule_item.rule_id if result.rule_item else "",
    }


def _get_result_or_404(result_id: str):
    result = ReviewResultMR.objects.select_related("rule_item", "review_task").filter(id=result_id).first()
    if result:
        return result
    return get_object_or_404(ReviewResultBranch.objects.select_related("rule_item", "review_task"), id=result_id)


def _reply_kwargs(result):
    if isinstance(result, ReviewResultBranch):
        return {"branch_result": result}
    return {"mr_result": result}


@csrf_exempt
@require_POST
def create_mr_review(request: HttpRequest) -> JsonResponse:
    if not _check_internal_token(request):
        return JsonResponse({"detail": "invalid internal token"}, status=403)
    payload = _parse_json(request)
    payload["scope"] = ReviewScope.MERGE_REQUEST
    error = _validate_create_payload(payload, scope=ReviewScope.MERGE_REQUEST)
    if error:
        return JsonResponse({"detail": error}, status=400)
    task = _create_review_task(payload, request.user)
    return JsonResponse({"task_id": str(task.id), "status": task.status}, status=202)


@csrf_exempt
@require_POST
def create_branch_review(request: HttpRequest) -> JsonResponse:
    if not _check_internal_token(request):
        return JsonResponse({"detail": "invalid internal token"}, status=403)
    payload = _parse_json(request)
    payload["scope"] = ReviewScope.BRANCH
    error = _validate_create_payload(payload, scope=ReviewScope.BRANCH)
    if error:
        return JsonResponse({"detail": error}, status=400)
    task = _create_review_task(payload, request.user)
    return JsonResponse({"task_id": str(task.id), "status": task.status}, status=202)


@require_GET
def task_detail_api(request: HttpRequest, task_id: str) -> JsonResponse:
    task = get_object_or_404(ReviewTask.objects.select_related("review_request"), id=task_id)
    if task.review_request.scope == ReviewScope.BRANCH:
        result_count = ReviewResultBranch.objects.filter(review_task=task).count()
    else:
        result_count = ReviewResultMR.objects.filter(review_task=task).count()
    return JsonResponse(
        {
            "task_id": str(task.id),
            "status": task.status,
            "stage": task.stage,
            "message": task.progress_message,
            "failure_reason": task.failure_reason,
            "result_count": result_count,
            "request": {
                "scope": task.review_request.scope,
                "project_key": task.review_request.project_key,
                "mr_id": task.review_request.mr_id,
                "source_branch": task.review_request.source_branch,
                "target_branch": task.review_request.target_branch,
            },
        }
    )


@login_required
@require_GET
def results_api(request: HttpRequest) -> JsonResponse:
    scope = request.GET.get("scope")
    mr_queryset = ReviewResultMR.objects.select_related("rule_item", "review_task").all()
    branch_queryset = ReviewResultBranch.objects.select_related("rule_item", "review_task").all()
    for field in ("project_key", "status", "language"):
        value = request.GET.get(field)
        if value:
            mr_queryset = mr_queryset.filter(**{field: value})
            branch_queryset = branch_queryset.filter(**{field: value})
    if request.GET.get("mr_id"):
        mr_queryset = mr_queryset.filter(mr_id=request.GET["mr_id"])
    if request.GET.get("branch_name"):
        branch_queryset = branch_queryset.filter(branch_name=request.GET["branch_name"])
    items = []
    if scope != ReviewScope.BRANCH:
        items.extend(_serialize_result(result) for result in mr_queryset[:100])
    if scope != ReviewScope.MERGE_REQUEST:
        items.extend(_serialize_result(result) for result in branch_queryset[:100])
    items.sort(key=lambda item: (item["project_key"], item["file_path"], item["start_line"]))
    return JsonResponse({"items": items[:200]})


@login_required
@csrf_exempt
@require_POST
def result_reply_api(request: HttpRequest, result_id: str) -> JsonResponse:
    result = _get_result_or_404(result_id)
    payload = _parse_json(request)
    if not payload.get("content"):
        return JsonResponse({"detail": "content required"}, status=400)
    reply = ResultReply.objects.create(user=request.user, content=payload["content"], **_reply_kwargs(result))
    return JsonResponse({"reply_id": reply.id})


@login_required
@csrf_exempt
@require_POST
def result_status_api(request: HttpRequest, result_id: str) -> JsonResponse:
    result = _get_result_or_404(result_id)
    payload = _parse_json(request)
    status = payload.get("status")
    if status not in ReviewIssueStatus.values:
        return JsonResponse({"detail": "invalid status"}, status=400)
    result.status = status
    result.save(update_fields=["status"])
    ResultReply.objects.create(
        user=request.user,
        content=f"状态更新为：{status}",
        action_type="status_change",
        **_reply_kwargs(result),
    )
    return JsonResponse({"id": str(result.id), "status": status})


@staff_member_required
@csrf_exempt
@require_POST
def admin_requeue_api(request: HttpRequest) -> JsonResponse:
    payload = _parse_json(request)
    task = get_object_or_404(ReviewTask, id=payload.get("task_id"))
    task.status = ReviewTaskStatus.PENDING
    task.failure_reason = ""
    task.save(update_fields=["status", "failure_reason"])
    async_result = enqueue_review_task.delay(str(task.id))
    task.celery_task_id = async_result.id
    task.save(update_fields=["celery_task_id"])
    return JsonResponse({"task_id": str(task.id), "status": task.status})


@staff_member_required
@csrf_exempt
@require_POST
def admin_cancel_api(request: HttpRequest) -> JsonResponse:
    payload = _parse_json(request)
    task = get_object_or_404(ReviewTask, id=payload.get("task_id"))
    task.status = ReviewTaskStatus.CANCELED
    task.progress_message = "管理员取消任务"
    task.save(update_fields=["status", "progress_message"])
    return JsonResponse({"task_id": str(task.id), "status": task.status})


@staff_member_required
@csrf_exempt
@require_POST
def admin_prioritize_api(request: HttpRequest) -> JsonResponse:
    payload = _parse_json(request)
    task = get_object_or_404(ReviewTask, id=payload.get("task_id"))
    task.priority = int(payload.get("priority", 0))
    task.save(update_fields=["priority"])
    return JsonResponse({"task_id": str(task.id), "priority": task.priority})


@staff_member_required
@csrf_exempt
@require_POST
def admin_manual_api(request: HttpRequest) -> JsonResponse:
    payload = _parse_json(request)
    payload["submitted_via"] = "admin_manual"
    task = _create_review_task(payload, request.user)
    return JsonResponse({"task_id": str(task.id), "status": task.status}, status=202)


@login_required
def task_list_view(request: HttpRequest) -> HttpResponse:
    tasks = ReviewTask.objects.select_related("review_request").order_by("-created_at")[:100]
    return render(request, "reviews/task_list.html", {"tasks": tasks})


@login_required
def result_list_view(request: HttpRequest) -> HttpResponse:
    scope = request.GET.get("scope")
    mr_results = ReviewResultMR.objects.select_related("rule_item", "review_task").all()
    branch_results = ReviewResultBranch.objects.select_related("rule_item", "review_task").all()
    if request.GET.get("status"):
        mr_results = mr_results.filter(status=request.GET["status"])
        branch_results = branch_results.filter(status=request.GET["status"])
    if request.GET.get("mr_id"):
        mr_results = mr_results.filter(mr_id=request.GET["mr_id"])
    if request.GET.get("branch_name"):
        branch_results = branch_results.filter(branch_name=request.GET["branch_name"])
    results = []
    if scope != ReviewScope.BRANCH:
        results.extend(list(mr_results[:100]))
    if scope != ReviewScope.MERGE_REQUEST:
        results.extend(list(branch_results[:100]))
    results.sort(key=lambda result: (result.project_key, result.file_path, result.start_line))
    return render(
        request,
        "reviews/result_list.html",
        {"results": results[:200], "status_choices": ReviewIssueStatus.choices, "scope_choices": ReviewScope.choices},
    )


@login_required
def result_detail_view(request: HttpRequest, result_id: str) -> HttpResponse:
    result = _get_result_or_404(result_id)
    if request.method == "POST":
        if request.POST.get("reply_content"):
            ResultReply.objects.create(user=request.user, content=request.POST["reply_content"], **_reply_kwargs(result))
        if request.POST.get("status") in ReviewIssueStatus.values:
            result.status = request.POST["status"]
            result.save(update_fields=["status"])
        return redirect("reviews:result-detail", result_id=result_id)
    return render(
        request,
        "reviews/result_detail.html",
        {
            "result": result,
            "status_choices": ReviewIssueStatus.choices,
            "scope": ReviewScope.BRANCH if isinstance(result, ReviewResultBranch) else ReviewScope.MERGE_REQUEST,
        },
    )
