from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.db.models import Count, Avg, Subquery, OuterRef
import json

from .forms import TopicForm
from .models import Topic, TopicReaction, Message

User = get_user_model()

@login_required
def topic_create(request):
    if request.method == 'POST':
        form = TopicForm(request.POST)
        if form.is_valid():
            topic = form.save(commit=False)
            topic.creator = request.user
            topic.save()
            form.save_m2m()
            messages.success(request, 'Пост успешно создан!')
            return redirect('home')
    else:
        form = TopicForm()

    return render(request, 'main/topic_create.html', {'form': form})


def home(request):
    sort = request.GET.get('sort', 'new')

    if sort == 'hot':
        topics = Topic.objects.annotate(
            avg_rating=Avg('reactions__reaction'),
            votes_count=Count('reactions')
        ).order_by('-avg_rating', '-votes_count')
    elif sort == 'rated':
        topics = Topic.objects.annotate(
            avg_rating=Avg('reactions__reaction'),
            votes_count=Count('reactions')
        ).order_by('-avg_rating')
    else:
        topics = Topic.objects.all().order_by('-created_at')

    # Добавляем оценку текущего пользователя для подсветки кнопок
    if request.user.is_authenticated:
        my_reactions = TopicReaction.objects.filter(
            topic=OuterRef('pk'),
            reaction_author=request.user
        ).values('reaction')[:1]
        topics = topics.annotate(my_score=Subquery(my_reactions))

    all_users = User.objects.all()
    if request.user.is_authenticated:
        all_users = all_users.exclude(id=request.user.id)

    return render(request, 'main/home.html', {
        'topics': topics,
        'all_users': all_users,
        'sort': sort,
    })


@require_POST
def rate_topic(request, topic_id):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Auth required'}, status=401)

    try:
        data = json.loads(request.body)
        score = float(data.get('score'))

        if score < 1 or score > 5:
            return JsonResponse({'error': 'Invalid score'}, status=400)

        topic = get_object_or_404(Topic, id=topic_id)

        reaction, created = TopicReaction.objects.update_or_create(
            topic=topic,
            reaction_author=request.user,
            defaults={'reaction': score}
        )

        stats = TopicReaction.objects.filter(topic=topic).aggregate(
            avg=Avg('reaction'),
            count=Count('id')
        )

        return JsonResponse({
            'avg_score': round(stats['avg'], 1) if stats['avg'] else 0.0,
            'my_score': score,
            'count': stats['count']
        })
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@require_POST
def react_message(request, topic_id):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Auth required'}, status=401)

    try:
        data = json.loads(request.body)
        delta = int(data.get('delta', 1))

        topic = get_object_or_404(Topic, id=topic_id)
        topic.replies_count += delta
        if topic.replies_count < 0:
            topic.replies_count = 0
        topic.save()

        return JsonResponse({'reaction': topic.replies_count})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)