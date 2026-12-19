import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, OuterRef, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from . import services
from .models import Message
from .forms import TopicForm
from .models import Topic, TopicReaction

User = get_user_model()


@login_required
def topic_create(request):
    if request.method == "POST":
        form = TopicForm(request.POST, request.FILES)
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

    return render(
        request,
        "main/home.html",
        {
            "topics": topics,
            "all_users": all_users,
            "sort": sort,
        },
    )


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
    
def topic_detail(request, topic_id):
    topic = get_object_or_404(
        Topic.objects.select_related("creator").prefetch_related("categories"),
        id=topic_id,
    )
    comments = services.get_topic_messages(
        topic_id=topic.id,
        current_user_id=request.user.id if request.user.is_authenticated else None,
    )
    return render(
        request,
        "main/topic_detail.html",
        {
            "topic": topic,
            "comments": comments,
        },
    )


@login_required
@require_POST
def comment_create(request, topic_id):
    text = request.POST.get("text", "").strip()
    parent_id = request.POST.get("parent_id") or None
    files = request.FILES.getlist("files")
    try:
        services.create_message(
            topic_id=topic_id,
            sender_id=request.user.id,
            text=text,
            parent_id=int(parent_id) if parent_id else None,
            files=files,
        )
        messages.success(request, "Комментарий добавлен.")
    except Exception as e:
        messages.error(request, str(e))
    return redirect("topic_detail", topic_id=topic_id)


@login_required
@require_POST
def comment_update(request, message_id):
    msg = get_object_or_404(Message, id=message_id)
    new_text = request.POST.get("text", "").strip()
    try:
        services.update_message(
            message_id=msg.id,
            user_id=request.user.id,
            new_text=new_text,
        )
        messages.success(request, "Комментарий обновлён.")
    except Exception as e:
        messages.error(request, str(e))
    return redirect("topic_detail", topic_id=msg.topic_id)


@login_required
@require_POST
def comment_delete(request, message_id):
    msg = get_object_or_404(Message, id=message_id)
    try:
        services.delete_message(
            message_id=msg.id,
            user_id=request.user.id,
        )
        messages.success(request, "Комментарий удалён.")
    except Exception as e:
        messages.error(request, str(e))
    return redirect("topic_detail", topic_id=msg.topic_id)