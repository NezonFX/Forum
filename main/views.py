from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from .forms import TopicForm
from .models import Topic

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
    topics = Topic.objects.all().order_by('-created_at')
    return render(request, 'main/home.html', {'topics': topics})