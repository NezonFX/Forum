import os
import random

from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q, F, Case, When
from .models import *

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


## User ----------------------------------------------------------------------------------

def register_user(username: str, email: str, password: str) -> dict:
    """
       Регистрирует нового пользователя с хэшированием пароля.
       Выбрасывает ValidationError, если username или email уже заняты.
       """
    if User.objects.filter(username=username).exists():
        raise ValidationError("Пользователь с таким именем уже существует.")

    if User.objects.filter(email=email).exists():
        raise ValidationError("Пользователь с таким email уже существует.")

    user = User.objects.create_user(
        username=username,
        email=email,
        password=password
    )

    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": user.role,
    }


def authenticate_user(username: str, password: str) -> dict | None:
    """
    Проверяет логин и пароль. Возвращает словарь с базовыми данными или None.
    """
    user =authenticate(username=username,password=password)

    if not user:
        return None

    return {
        "id": user.id,
        "username": user.username,
        "profile_photo_url": user.profile_photo_path.url if user.profile_photo_path else None,
        "role": user.role,
    }


def update_user_profile(user_id, email=None, avatar_file=None):
    """
    Обновляет email и/или аватар пользователя, возвращая актуальный профиль.
    """
    user = User.objects.filter(id=user_id).first()

    if not user:
        raise ValidationError("Пользователь не найден.")

    if email is not None and email!= user.email:
        if User.objects.filter(email=email).exclude(id=user_id).exists():
            raise ValidationError("Этот email уже используется другим аккаунтом.")
        user.email = email

    if avatar_file is not None:
        if user.profile_photo_path:
            user.profile_photo_path.delete(save=False)
        user.profile_photo_path = avatar_file

    user.save()
    return get_user_profile(user_id)

def change_user_role(admin_id:int, target_user_id:int, new_role):
    """
    Меняет роль пользователя. Доступно только администраторам (role == 'admin').
    """
    admin = User.objects.filter(id=admin_id).first()
    if not admin or admin.role != "admin":
        raise PermissionDenied("Недостаточно прав для изменения ролей.")

    valid_roles = {choice[0] for choice in User.ROLE_CHOICES}
    if new_role not in valid_roles:
        raise ValidationError(f"Недопустимая роль. Доступные варианты: {', '.join(valid_roles)}")

    target_user=User.objects.filter(id=target_user_id).first()
    if not target_user:
        raise ValidationError("Целевой пользователь не найден.")

    target_user.role=new_role
    target_user.is_staff=new_role in ("moderator", "admin")
    target_user.save(update_fields=["role", "is_staff"])

    return {
        "user_id": target_user.id,
        "role": target_user.role,
    }

def get_user_profile(user_id: int) -> dict | None:
    """
    Возвращает словарь с данными профиля пользователя и его статистикой.
    Если пользователь не найден, возвращает None.
    """
    user = (
        User.objects
        .filter(id=user_id)
        .annotate(
            # Считаем количество созданных пользователем тем
            topics_count=Count('topics', distinct=True),
            # Считаем только активные (не удалённые) сообщения пользователя
            messages_count=Count(
                'messages',
                filter=Q(messages__is_deleted=False),
                distinct=True
            )
        )
        .first()
    )

    if not user:
        return None

    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "profile_photo_url": user.profile_photo_path.url if user.profile_photo_path else None,
        "date_joined": user.date_joined.strftime("%Y-%m-%d %H:%M"),
        "topics_count": user.topics_count,
        "messages_count": user.messages_count,
    }

def request_password_reset(email: str) -> bool:
    """
    Генерирует 6-значный код и отправляет его на почту пользователя.
    Всегда возвращает True, чтобы нельзя было проверить существование email в базе.
    """
    user = User.objects.filter(email=email).first()
    if not user:
        return True

    PasswordResetCode.objects.filter(user=user).delete()

    code = f"{random.randint(0, 999999):06d}"
    PasswordResetCode.objects.create(user=user, code=code)

    send_mail(
        subject="Код для сброса пароля на форуме",
        message=f"Ваш код подтверждения: {code}\nКод действителен в течение 10 минут.",
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@forum.local"),
        recipient_list=[user.email],
        fail_silently=False,
    )
    return True

def confirm_password_reset(email: str, code: str, new_password: str) -> bool:
    """
    Проверяет код и устанавливает новый пароль (с хэшированием).
    """
    reset_obj = (
        PasswordResetCode.objects
        .select_related("user")
        .filter(user__email=email, code=code)
        .first()
    )

    if not reset_obj:
        raise ValidationError("Неверный код подтверждения или email.")

    if not reset_obj.is_valid():
        reset_obj.delete()
        raise ValidationError("Срок действия кода истёк. Запросите новый код.")

    user = reset_obj.user
    user.set_password(new_password)
    user.save(update_fields=["password"])

    reset_obj.delete()
    return True

## Topic and categories -----------------------------------------------------------------

def _check_topic_edit_permission(topic: Topic, user_id: int) -> User:
    """
    Вспомогательная функция: проверяет, может ли пользователь менять или удалять тему.
    Доступ разрешён создателю темы, модератору или администратору.
    """
    user = User.objects.filter(id=user_id).first()
    if not user:
        raise ValidationError("Пользователь не найден.")

    is_creator = topic.creator_id == user.id
    is_staff = user.role in ("moderator", "admin")

    if not (is_creator or is_staff):
        raise PermissionDenied("У вас нет прав для изменения этой темы.")

    return user

def get_all_categories() -> list[dict]:
    """
    Возвращает список всех категорий для фильтров и формы создания темы.
    """
    categories=Category.objects.all().order_by("title")
    return [{"id":cat.id,"title":cat.title} for cat in categories]

def get_topics(
    category_ids: list[int] = None,
    status: str = None,
    search_query: str = None,
    sort_by: str = "-created_at"
) -> list[dict]:
    """
    Возвращает отфильтрованный и отсортированный список тем.
    """

    allowed_sorts = {
        "-created_at", "created_at",
        "-views_count", "views_count",
        "-replies_count", "replies_count",
        "-rating", "rating",
    }

    if sort_by not in allowed_sorts:
        sort_by="-created_at"

    queryset=Topic.objects.select_related("creator").prefetch_related("categories")

    if category_ids:
        for category_id in category_ids:
            queryset = queryset.filter(categories__id=category_id)

    if status  is not None:
        queryset = queryset.filter(status  =status )

    if search_query:
        queryset = queryset.filter(
            Q(title__icontains=search_query) | Q(description__icontains=search_query)
        )
    topics=queryset.distinct().order_by(sort_by)
    return [
        {
            "id": topic.id,
            "title": topic.title,
            "status": topic.status,
            "creator_username": topic.creator.username if topic.creator else "Удалённый пользователь",
            "categories": [cat.title for cat in topic.categories.all()],
            "views_count": topic.views_count,
            "replies_count": topic.replies_count,
            "rating": round(topic.rating, 2),
            "created_at": topic.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for topic in topics
    ]

def get_topic_detail(topic_id: int, current_user_id: int = None) -> dict | None:
    """
    Увеличивает счётчик просмотров на 1 и возвращает полную информацию о теме,
    включая статус подписки и оценку текущего пользователя.
    """
    updated_count = Topic.objects.filter(id=topic_id).update(views_count=F("views_count") + 1)
    if not updated_count:
        return None
    topic=(
        Topic.objects.select_related("creator")
        .prefetch_related("categories")
        .filter(id=topic_id)
        .first()
    )

    is_subscribed = False
    user_reaction = None

    if current_user_id is not None:
        is_subscribed=TopicSubscription.objects.filter(topic_id=topic_id,subscriber_id=current_user_id).exists()

        reaction_obj= TopicReaction.objects.filter(topic_id=topic_id,reaction_author_id=current_user_id).first()

        if reaction_obj:
            user_reaction=reaction_obj.reaction

    return {
        "id": topic.id,
        "title": topic.title,
        "description": topic.description,
        "status": topic.status,
        "creator_id": topic.creator_id,
        "creator_username": topic.creator.username if topic.creator else "Удалённый пользователь",
        "creator_avatar": (
            topic.creator.profile_photo_path.url
            if topic.creator and topic.creator.profile_photo_path
            else None
        ),
        "categories": [{"id": cat.id, "title": cat.title} for cat in topic.categories.all()],
        "views_count": topic.views_count,
        "replies_count": topic.replies_count,
        "rating": round(topic.rating, 2),
        "created_at": topic.created_at.strftime("%Y-%m-%d %H:%M"),
        "is_subscribed": is_subscribed,
        "user_reaction": user_reaction,
    }

def create_topic(
    creator_id: int,
    title: str,
    description: str,
    category_ids: list[int] = None
) -> dict:
    """
    Создаёт новую тему и привязывает к ней выбранные категории.
    """
    creator=User.objects.filter(id=creator_id).first()
    if not creator:
        raise ValidationError("Автор не найден.")

    if not title or not title.strip():
        raise ValidationError("Заголовок темы не может быть пустым.")

    topic=Topic.objects.create(
        creator=creator,
        title=title.strip(),
        description=description
    )
    if category_ids:
        valid_categories=Category.objects.filter(id__in=category_ids)
        topic.categories.set(valid_categories)

    return {
        "id": topic.id,
        "title": topic.title,
        "status": topic.status,
        "description": topic.description,
        "creator_username": creator.username,
        "categories": [cat.title for cat in topic.categories.all()],
        "created_at": topic.created_at.strftime("%Y-%m-%d %H:%M"),
    }

def update_topic(
    topic_id: int,
    user_id: int,
    title: str = None,
    description: str = None,
    category_ids: list[int] = None
) -> dict:
    """
    Обновляет заголовок, описание или категории темы (доступно автору или модератору/админу).
    """
    topic=Topic.objects.filter(id=topic_id).first()
    if not topic:
        raise ValidationError("Тема не найдена.")

    _check_topic_edit_permission(topic,user_id)

    if title is not None:
        if not title.strip():
            raise ValidationError("Заголовок темы не может быть пустым.")
        topic.title = title.strip()

    if description is not None:
        topic.description=description

    topic.save()

    if category_ids:
        valid_categories=Category.objects.filter(id__in=category_ids)
        topic.categories.set(valid_categories)

    return {
        "id": topic.id,
        "title": topic.title,
        "status": topic.status,
        "description": topic.description,
        "categories": [cat.title for cat in topic.categories.all()],
    }

def change_topic_status(topic_id: int, user_id: int, new_status: str) -> dict:
    """
    Меняет статус темы ('open', 'closed', 'pinned').
    Закреплять ('pinned') могут только модераторы и админы.
    """
    topic = Topic.objects.filter(id=topic_id).first()
    if not topic:
        raise ValidationError("Тема не найдена.")

    user=_check_topic_edit_permission(topic, user_id)

    valid_statuses = {choice[0] for choice in Topic.STATUS_CHOICES}
    if new_status not in valid_statuses:
        raise ValidationError(f"Недопустимый статус. Варианты: {', '.join(valid_statuses)}")

    if new_status == "pinned" and user.role not in ("moderator", "admin"):
        raise PermissionDenied("Закреплять темы могут только модераторы и администраторы.")

    topic.status = new_status
    topic.save(update_fields=["status"])

    return {
        "id": topic.id,
        "status": topic.status,
    }

def delete_topic(topic_id: int, user_id: int) -> bool:
    """
    Удаляет тему из базы данных (доступно автору или модератору/админу).
    """
    topic = Topic.objects.filter(id=topic_id).first()
    if not topic:
        raise ValidationError("Тема не найдена.")

    _check_topic_edit_permission(topic, user_id)
    topic.delete()
    return True

def create_category(user_id: int, title: str) -> dict:
    """
    Создаёт новую категорию (доступно только модераторам и администраторам).
    """
    user = User.objects.filter(id=user_id).first()
    if not user or user.role not in ("moderator", "admin"):
        raise PermissionDenied("Создавать категории могут только модераторы и администраторы.")

    if not title or not title.strip():
        raise ValidationError("Название категории не может быть пустым.")

    clean_title = title.strip()
    if Category.objects.filter(title__iexact=clean_title).exists():
        raise ValidationError("Такая категория уже существует.")

    category = Category.objects.create(title=clean_title)


    return {
        "id":category.id,
        "title": category.title
    }

def delete_category(user_id: int, category_id: int) -> bool:
    """
    Удаляет категорию из базы данных (доступно только модераторам и администраторам).
    """
    user = User.objects.filter(id=user_id).first()
    if not user or user.role not in ("moderator", "admin"):
        raise PermissionDenied("Удалять категории могут только модераторы и администраторы.")

    category = Category.objects.filter(id=category_id).first()
    if not category:
        raise ValidationError("Категория не найдена.")

    category.delete()
    return True

## Message Attachment Notification -------------------------------------------------------

def _is_image_file(file_obj) -> bool:
    """Определяет по расширению файла, является ли он изображением."""
    ext = os.path.splitext(file_obj.name)[1].lower()
    return ext in IMAGE_EXTENSIONS

def get_topic_messages(topic_id: int, current_user_id: int = None) -> list[dict]:
    """
    Возвращает список всех сообщений в теме с вложениями и оценкой текущего пользователя.
    Для удалённых сообщений (is_delited=True) скрывает реальный текст и файлы.
    """
    messages = (
        Message.objects
        .filter(topic_id=topic_id)
        .select_related("sender")
        .prefetch_related("attachments")
        .order_by("created_at")
    )

    user_reactions_map = {}
    if current_user_id is not None:
        reactions = MessageReaction.objects.filter(
            message__topic_id=topic_id,
            reaction_author_id=current_user_id
        ).values_list("message_id", "reaction")
        user_reactions_map = dict(reactions)

    result = []
    for msg in messages:
        if msg.is_deleted:
            text = "Сообщение удалено"
            attachments_data = []
        else:
            text = msg.text
            attachments_data = [
                {
                    "id": att.id,
                    "url": att.file.url,
                    "is_image": att.is_image,
                }
                for att in msg.attachments.all()
            ]

        result.append({
            "id": msg.id,
            "text": text,
            "sender_id": msg.sender_id,
            "sender_username": msg.sender.username if msg.sender else "Удалённый пользователь",
            "sender_avatar": (
                msg.sender.profile_photo_path.url
                if msg.sender and msg.sender.profile_photo_path
                else None
            ),
            "sender_role": msg.sender.role if msg.sender else None,
            "parent_id": msg.parent_id,
            "is_edited": msg.is_edited,
            "is_deleted": msg.is_deleted,
            "rating": round(msg.rating, 2),
            "user_reaction": user_reactions_map.get(msg.id),
            "attachments": attachments_data,
            "created_at": msg.created_at.strftime("%Y-%m-%d %H:%M"),
        })

    return result


@transaction.atomic
def create_message(
    topic_id: int,
    sender_id: int,
    text: str,
    parent_id: int = None,
    files: list = None
) -> dict:
    """
    Создаёт новое сообщение в теме, сохраняет прикреплённые файлы,
    увеличивает счётчик replies_count и рассылает уведомления подписчикам темы.
    """
    topic = Topic.objects.filter(id=topic_id).first()
    if not topic:
        raise ValidationError("Тема не найдена.")

    if topic.status == "closed":
        raise PermissionDenied("Нельзя оставлять сообщения в закрытой теме.")

    sender = User.objects.filter(id=sender_id).first()
    if not sender:
        raise ValidationError("Пользователь не найден.")

    if (not text or not text.strip()) and not files:
        raise ValidationError("Сообщение не может быть пустым без прикреплённых файлов.")

    parent_msg = None
    if parent_id is not None:
        parent_msg = Message.objects.filter(id=parent_id, topic_id=topic_id).first()
        if not parent_msg:
            raise ValidationError("Родительское сообщение не найдено в этой теме.")

    message = Message.objects.create(
        topic=topic,
        sender=sender,
        text=text.strip() if text else "",
        parant=parent_msg
    )

    attachments_data = []
    if files:
        for f in files:
            att = Attachment.objects.create(
                message=message,
                file=f,
                is_image=_is_image_file(f)
            )
            attachments_data.append({
                "id": att.id,
                "url": att.file.url,
                "is_image": att.is_image,
            })

    Topic.objects.filter(id=topic_id).update(replies_count=F("replies_count") + 1)

    subscriber_ids = (
        TopicSubscription.objects
        .filter(topic_id=topic_id)
        .exclude(subscriber_id=sender_id)
        .values_list("subscriber_id", flat=True)
    )
    notifications = [
        Notification(recipient_id=sub_id, topic_id=topic_id, message=message)
        for sub_id in subscriber_ids
    ]
    if notifications:
        Notification.objects.bulk_create(notifications)

    return {
        "id": message.id,
        "text": message.text,
        "sender_id": sender.id,
        "sender_username": sender.username,
        "sender_avatar": sender.profile_photo_path.url if sender.profile_photo_path else None,
        "sender_role": sender.role,
        "parant_id": message.parant_id,
        "is_edited": message.is_edited,
        "is_delited": message.is_delited,
        "rating": 0.0,
        "user_reaction": None,
        "attachments": attachments_data,
        "created_at": message.created_at.strftime("%Y-%m-%d %H:%M"),
    }


def update_message(message_id: int, user_id: int, new_text: str) -> dict:
    """
    Редактирует текст сообщения (доступно только автору, если сообщение не удалено).
    """
    message = Message.objects.select_related("sender", "topic").filter(id=message_id).first()
    if not message:
        raise ValidationError("Сообщение не найдено.")

    if message.is_delited:
        raise ValidationError("Нельзя редактировать удалённое сообщение.")

    if message.topic.status == "closed":
        raise PermissionDenied("Нельзя редактировать сообщения в закрытой теме.")

    if message.sender_id != user_id:
        raise PermissionDenied("Редактировать сообщение может только его автор.")

    if not new_text or not new_text.strip():
        raise ValidationError("Текст сообщения не может быть пустым.")

    message.text = new_text.strip()
    message.is_edited = True
    message.save(update_fields=["text", "is_edited"])

    return {
        "id": message.id,
        "text": message.text,
        "is_edited": message.is_edited,
    }


@transaction.atomic
def delete_message(message_id: int, user_id: int) -> bool:
    """
    Мягкое удаление сообщения: ставит is_delited=True и уменьшает replies_count темы.
    Доступно автору сообщения, модератору или администратору.
    """
    message = Message.objects.filter(id=message_id).first()
    if not message:
        raise ValidationError("Сообщение не найдено.")

    if message.is_deleted:
        return True

    user = User.objects.filter(id=user_id).first()
    if not user:
        raise ValidationError("Пользователь не найден.")

    is_author = message.sender_id == user.id
    is_staff = user.role in ("moderator", "admin")

    if not (is_author or is_staff):
        raise PermissionDenied("У вас нет прав для удаления этого сообщения.")

    message.is_deleted = True
    message.save(update_fields=["is_delited"])

    Topic.objects.filter(id=message.topic_id).update(
        replies_count=Case(
            When(replies_count__gt=0, then=F("replies_count") - 1),
            default=0
        )
    )

    return True