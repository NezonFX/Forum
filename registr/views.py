from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .forms import LoginForm, RegisterForm


def register_view(request):
    if request.user.is_authenticated:
        return redirect("profile")

    if request.method == "POST":
        form = RegisterForm(request.POST, request.FILES)
        if form.is_valid():
            user = form.save()
            login(request, user)
            if form.cleaned_data.get("remember_me"):
                request.session.set_expiry(60 * 60 * 24 * 30)
            else:
                request.session.set_expiry(0)
            messages.success(request, "Регистрация прошла успешно!")
            return redirect("profile")
        messages.error(request, "Проверьте ошибки в форме")
    else:
        form = RegisterForm()

    return render(request, "registr/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("profile")

    if request.method == "POST":
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            if form.cleaned_data.get("remember_me"):
                request.session.set_expiry(60 * 60 * 24 * 30)
            else:
                request.session.set_expiry(0)
            return redirect("profile")
        messages.error(request, "Неверный логин или пароль")
    else:
        form = LoginForm(request)

    return render(request, "registr/login.html", {"form": form})


def logout_view(request):
    logout(request)
    return redirect("login")


@login_required(login_url="login")
def profile_view(request):
    if request.method == "POST":
        photo = request.FILES.get("profile_photo_path")
        if photo:
            request.user.profile_photo_path = photo
            request.user.save()
            messages.success(request, "Фото профиля обновлено")
        return redirect("profile")

    return render(request, "registr/profile.html")