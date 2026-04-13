from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("api/", include("apps.reviews.api_urls")),
    path("reviews/", include("apps.reviews.urls")),
    path("", include("apps.dashboard.urls")),
]
