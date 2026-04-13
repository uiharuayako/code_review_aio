from django.urls import path

from apps.reviews import views

urlpatterns = [
    path("reviews/mr", views.create_mr_review, name="api-review-create"),
    path("reviews/branch", views.create_branch_review, name="api-branch-review-create"),
    path("reviews/tasks/<uuid:task_id>", views.task_detail_api, name="api-task-detail"),
    path("reviews/results", views.results_api, name="api-results"),
    path("reviews/results/<uuid:result_id>/reply", views.result_reply_api, name="api-result-reply"),
    path("reviews/results/<uuid:result_id>/status", views.result_status_api, name="api-result-status"),
    path("admin/reviews/requeue", views.admin_requeue_api, name="api-admin-requeue"),
    path("admin/reviews/cancel", views.admin_cancel_api, name="api-admin-cancel"),
    path("admin/reviews/prioritize", views.admin_prioritize_api, name="api-admin-prioritize"),
    path("admin/reviews/manual", views.admin_manual_api, name="api-admin-manual"),
]
