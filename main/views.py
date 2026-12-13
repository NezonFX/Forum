import json

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, OuterRef, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import LoginForm, RegisterForm, TopicForm
from .models import Message, Topic, TopicReaction

User = get_user_model()


def register_view(request):
    if request.user.is_authenticated:
        return redirect("profile")

    if request.method == "POST":
        form = RegisterForm(request.POST, request.FILES)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, "Регистрация прошла успешно!")
            return redirect("profile")
        else:
            messages.error(request, "Проверьте ошибки в форме")
    else:
        form = RegisterForm()

    return render(request, "main/register.html", {"form": form})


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
        else:
            messages.error(request, "Неверный логин или пароль")
    else:
        form = LoginForm(request)

    return render(request, "main/login.html", {"form": form})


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

    return render(request, "main/profile.html")


@login_required(login_url="login")
def messages_view(request):
    return render(request, "main/messages.html")


@login_required
def topic_create(request):
    if request.method == "POST":
        form = TopicForm(request.POST)
        if form.is_valid():
            topic = form.save(commit=False)
            topic.creator = request.user
            topic.save()
            form.save_m2m()
            messages.success(request, "Пост успешно создан!")
            return redirect("home")
    else:
        form = TopicForm()

    return render(request, "main/topic_create.html", {"form": form})


def home(request):
    sort = request.GET.get("sort", "new")

    if sort == "hot":
        topics = Topic.objects.annotate(
            avg_rating=Avg("reactions__reaction"),
            votes_count=Count("reactions"),
        ).order_by("-avg_rating", "-votes_count")
    elif sort == "rated":
        topics = Topic.objects.annotate(
            avg_rating=Avg("reactions__reaction"),
            votes_count=Count("reactions"),
        ).order_by("-avg_rating")
    else:
        topics = Topic.objects.all().order_by("-created_at")

    if request.user.is_authenticated:
        my_reactions = TopicReaction.objects.filter(
            topic=OuterRef("pk"),
            reaction_author=request.user,
        ).values("reaction")[:1]
        topics = topics.annotate(my_score=Subquery(my_reactions))

    all_users = User.objects.all()
    if request.user.is_authenticated:
        all_users = all_users.exclude(id=request.user.id)

    return render(request, "main/home.html", {
        "topics": topics,
        "all_users": all_users,
        "sort": sort,
    })


home_view = home


@require_POST
def rate_topic(request, topic_id):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Auth required"}, status=401)

    try:
        data = json.loads(request.body)
        score = float(data.get("score"))

        if score < 1 or score > 5:
            return JsonResponse({"error": "Invalid score"}, status=400)

        topic = get_object_or_404(Topic, id=topic_id)

        TopicReaction.objects.update_or_create(
            topic=topic,
            reaction_author=request.user,
            defaults={"reaction": score},
        )

        stats = TopicReaction.objects.filter(topic=topic).aggregate(
            avg=Avg("reaction"),
            count=Count("id"),
        )

        return JsonResponse({
            "avg_score": round(stats["avg"], 1) if stats["avg"] else 0.0,
            "my_score": score,
            "count": stats["count"],
        })
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)


@require_POST
def react_message(request, topic_id):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Auth required"}, status=401)

    try:
        data = json.loads(request.body)
        delta = int(data.get("delta", 1))

        topic = get_object_or_404(Topic, id=topic_id)
        topic.replies_count += delta
        if topic.replies_count < 0:
            topic.replies_count = 0
        topic.save()

        return JsonResponse({"reaction": topic.replies_count})
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)