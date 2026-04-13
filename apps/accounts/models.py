from django.contrib.auth.models import AbstractUser
from django.db import models


class AccountUser(AbstractUser):
    display_name = models.CharField(max_length=128, blank=True)
    employee_id = models.CharField(max_length=64, blank=True)

    def __str__(self) -> str:
        return self.display_name or self.username


class OAuthUserMapping(models.Model):
    user = models.ForeignKey(AccountUser, on_delete=models.CASCADE, related_name="oauth_mappings")
    provider = models.CharField(max_length=64, default="enterprise-oauth2")
    external_user_id = models.CharField(max_length=128)
    external_username = models.CharField(max_length=128, blank=True)
    access_token_preview = models.CharField(max_length=64, blank=True)
    raw_profile = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("provider", "external_user_id")

    def __str__(self) -> str:
        return f"{self.provider}:{self.external_user_id}"
