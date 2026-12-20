import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, F, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from . import services
from .forms import TopicForm
from .models import Message, Topic, TopicReaction, TopicVote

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

    # Отдельные подзапросы, чтобы JOIN-ы не искажали средние и счётчики
    rating_sq = (
        TopicReaction.objects.filter(topic=OuterRef("pk"))
        .values("topic").annotate(v=Avg("reaction")).values("v")
    )
    rating_cnt_sq = (
        TopicReaction.objects.filter(topic=OuterRef("pk"))
        .values("topic").annotate(v=Count("id")).values("v")
    )
    comments_sq = (
        Message.objects.filter(topic=OuterRef("pk"))  # добавь is_deleted=False, если не нужны удалённые
        .values("topic").annotate(v=Count("id")).values("v")
    )
    score_sq = (
        TopicVote.objects.filter(topic=OuterRef("pk"))
        .values("topic").annotate(v=Sum("value")).values("v")
    )

    topics = Topic.objects.select_related("creator").annotate(
        avg_rating=Subquery(rating_sq),
        votes_count=Coalesce(Subquery(rating_cnt_sq), 0),
        comments_count=Coalesce(Subquery(comments_sq), 0),
        vote_score=Coalesce(Subquery(score_sq), 0),
    )

    if sort == "hot":
        topics = topics.order_by(F("avg_rating").desc(nulls_last=True), "-votes_count", "-created_at")
    elif sort == "rated":
        topics = topics.order_by(F("avg_rating").desc(nulls_last=True), "-created_at")
    else:
        topics = topics.order_by("-created_at")

    if request.user.is_authenticated:
        my_rating = TopicReaction.objects.filter(
            topic=OuterRef("pk"), reaction_author=request.user
        ).values("reaction")[:1]
        my_vote = TopicVote.objects.filter(
            topic=OuterRef("pk"), user=request.user
        ).values("value")[:1]
        topics = topics.annotate(my_score=Subquery(my_rating), my_vote=Subquery(my_vote))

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
        delta = int(json.loads(request.body).get("delta"))
    except (ValueError, TypeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid delta"}, status=400)

    if delta not in (1, -1):
        return JsonResponse({"error": "Invalid delta"}, status=400)

    topic = get_object_or_404(Topic, id=topic_id)

    vote, created = TopicVote.objects.get_or_create(
        topic=topic, user=request.user, defaults={"value": delta}
    )
    if created:
        my_vote = delta
    elif vote.value == delta:      # повторный клик: снимаем голос
        my_vote = vote.value
    else:                          # противоположная стрелка: меняем голос
        vote.value = delta
        vote.save(update_fields=["value"])
        my_vote = delta

    score = TopicVote.objects.filter(topic=topic).aggregate(s=Sum("value"))["s"] or 0
    return JsonResponse({"score": score, "my_vote": my_vote})


def topic_detail(request, topic_id):
    rating_sq = (
        TopicReaction.objects.filter(topic=OuterRef("pk"))
        .values("topic").annotate(v=Avg("reaction")).values("v")
    )
    rating_cnt_sq = (
        TopicReaction.objects.filter(topic=OuterRef("pk"))
        .values("topic").annotate(v=Count("id")).values("v")
    )
    topic = get_object_or_404(
        Topic.objects.select_related("creator")
        .prefetch_related("categories")
        .annotate(
            avg_rating=Subquery(rating_sq),
            votes_count=Coalesce(Subquery(rating_cnt_sq), 0),
        ),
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