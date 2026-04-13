from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.shortcuts import render

from apps.reviews.models import ReviewResultBranch, ReviewResultMR, ReviewTask, ReviewTaskStatus


@login_required
def overview(request):
    status_counts = ReviewTask.objects.values("status").order_by("status").annotate(total=Count("id"))
    result_summary_map: dict[str, int] = {}
    for item in ReviewResultMR.objects.values("status").annotate(total=Count("id")):
        result_summary_map[item["status"]] = result_summary_map.get(item["status"], 0) + item["total"]
    for item in ReviewResultBranch.objects.values("status").annotate(total=Count("id")):
        result_summary_map[item["status"]] = result_summary_map.get(item["status"], 0) + item["total"]
    result_summary = [{"status": status, "total": total} for status, total in sorted(result_summary_map.items())]
    latest_tasks = ReviewTask.objects.select_related("review_request").order_by("-created_at")[:20]
    context = {
        "status_counts": status_counts,
        "result_summary": result_summary,
        "latest_tasks": latest_tasks,
        "total_running": ReviewTask.objects.filter(
            status__in=[ReviewTaskStatus.PENDING, ReviewTaskStatus.RUNNING]
        ).count(),
    }
    return render(request, "dashboard/overview.html", context)
