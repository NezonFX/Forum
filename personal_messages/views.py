from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from main.models import Chat, PersonalMessage
from django.db.models import Q

User = get_user_model()

@login_required
def chat_list(request):
    chats = Chat.objects.filter(Q(user1=request.user) | Q(user2=request.user)).order_by('-id')
    chat_data = []
    for chat in chats:
        companion = chat.user2 if chat.user1 == request.user else chat.user1
        last_message = chat.messages.last()
        chat_data.append({
            'chat': chat,
            'companion': companion,
            'last_message': last_message
        })

    return render(request, 'personal_messages/chat_list.html', {'chats': chat_data})


@login_required
def chat_detail(request, chat_id):
    chat = get_object_or_404(Chat, id=chat_id)
    if request.user != chat.user1 and request.user != chat.user2:
        return redirect('chat_list')

    companion = chat.user2 if chat.user1 == request.user else chat.user1
    messages = chat.messages.all().order_by('created_at')

    if request.method == 'POST':
        text = request.POST.get('text')
        if text:
            PersonalMessage.objects.create(
                chat=chat,
                sender=request.user,
                text=text
            )
            return redirect('chat_detail', chat_id=chat.id)

    return render(request, 'personal_messages/chat_detail.html', {
        'chat': chat,
        'companion': companion,
        'messages': messages
    })


@login_required
def start_chat(request, user_id):
    companion = get_object_or_404(User, id=user_id)
    if companion == request.user:
        return redirect('chat_list')
    user1, user2 = sorted([request.user, companion], key=lambda x: x.id)
    chat, created = Chat.objects.get_or_create(user1=user1, user2=user2)

    return redirect('chat_detail', chat_id=chat.id)