from django.urls import path

from apps.reviews import views

app_name = "reviews"

urlpatterns = [
    path("tasks/", views.task_list_view, name="task-list"),
    path("results/", views.result_list_view, name="result-list"),
    path("results/<uuid:result_id>/", views.result_detail_view, name="result-detail"),
]
