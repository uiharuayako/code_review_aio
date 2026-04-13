from authlib.integrations.requests_client import OAuth2Session
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from apps.accounts.models import AccountUser, OAuthUserMapping


def login_view(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    if not settings.OAUTH_CLIENT_ID or not settings.OAUTH_AUTHORIZE_URL:
        messages.error(request, "OAuth2 尚未配置，请联系管理员。")
        return redirect("/admin/login/")
    callback_url = request.build_absolute_uri(reverse("accounts:callback"))
    client = OAuth2Session(settings.OAUTH_CLIENT_ID, settings.OAUTH_CLIENT_SECRET, scope=settings.OAUTH_SCOPE)
    authorization_url, state = client.create_authorization_url(settings.OAUTH_AUTHORIZE_URL, redirect_uri=callback_url)
    request.session["oauth_state"] = state
    return redirect(authorization_url)


def callback_view(request: HttpRequest) -> HttpResponse:
    if not settings.OAUTH_CLIENT_ID or not settings.OAUTH_ACCESS_TOKEN_URL:
        messages.error(request, "OAuth2 尚未配置完成。")
        return redirect("/admin/login/")
    state = request.session.get("oauth_state")
    callback_url = request.build_absolute_uri(reverse("accounts:callback"))
    client = OAuth2Session(
        settings.OAUTH_CLIENT_ID,
        settings.OAUTH_CLIENT_SECRET,
        scope=settings.OAUTH_SCOPE,
        state=state,
        redirect_uri=callback_url,
    )
    token = client.fetch_token(
        settings.OAUTH_ACCESS_TOKEN_URL,
        authorization_response=request.build_absolute_uri(),
    )
    profile = {}
    if settings.OAUTH_USERINFO_URL:
        profile = client.get(settings.OAUTH_USERINFO_URL, token=token).json()
    external_id = str(profile.get("id") or profile.get("sub") or profile.get("user_id") or "")
    username = profile.get("preferred_username") or profile.get("username") or external_id or "oauth-user"
    email = profile.get("email", "")
    display_name = profile.get("name") or profile.get("display_name") or username
    user, _ = AccountUser.objects.get_or_create(
        username=username,
        defaults={"email": email, "display_name": display_name},
    )
    if display_name and user.display_name != display_name:
        user.display_name = display_name
    if email and user.email != email:
        user.email = email
    user.save(update_fields=["display_name", "email"])
    if external_id:
        OAuthUserMapping.objects.update_or_create(
            provider="enterprise-oauth2",
            external_user_id=external_id,
            defaults={
                "user": user,
                "external_username": username,
                "access_token_preview": token.get("access_token", "")[:24],
                "raw_profile": profile,
            },
        )
    login(request, user)
    return redirect(settings.LOGIN_REDIRECT_URL)


def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect(settings.LOGOUT_REDIRECT_URL)
