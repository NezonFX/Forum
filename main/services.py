import os
import random
from datetime import datetime, timezone as dt_timezone
from django.db.models import Count, Q, F, Case, When, Avg, Prefetch
from django.conf import settings
from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.mail import send_mail
from django.db import transaction
from .models import *

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


## User -----------------------------------------------------------------------------------------------------------------------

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
    user = authenticate(username=username, password=password)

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

    if email is not None and email != user.email:
        if User.objects.filter(email=email).exclude(id=user_id).exists():
            raise ValidationError("Этот email уже используется другим аккаунтом.")
        user.email = email

    if avatar_file is not None:
        if user.profile_photo_path:
            user.profile_photo_path.delete(save=False)
        user.profile_photo_path = avatar_file

    user.save()
    return get_user_profile(user_id)


def change_user_role(admin_id: int, target_user_id: int, new_role):
    """
    Меняет роль пользователя. Доступно только администраторам (role == 'admin').
    """
    admin = User.objects.filter(id=admin_id).first()
    if not admin or admin.role != "admin":
        raise PermissionDenied("Недостаточно прав для изменения ролей.")

    valid_roles = {choice[0] for choice in User.ROLE_CHOICES}
    if new_role not in valid_roles:
        raise ValidationError(f"Недопустимая роль. Доступные варианты: {', '.join(valid_roles)}")

    target_user = User.objects.filter(id=target_user_id).first()
    if not target_user:
        raise ValidationError("Целевой пользователь не найден.")

    target_user.role = new_role
    target_user.is_staff = new_role in ("moderator", "admin")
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
            topics_count=Count('topics', distinct=True),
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


## Topic and categories -----------------------------------------------------------------------------------------------------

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
    categories = Category.objects.all().order_by("title")
    return [{"id": cat.id, "title": cat.title} for cat in categories]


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
        sort_by = "-created_at"

    queryset = Topic.objects.select_related("creator").prefetch_related("categories")

    if category_ids:
        for category_id in category_ids:
            queryset = queryset.filter(categories__id=category_id)

    if status is not None:
        queryset = queryset.filter(status=status)

    if search_query:
        queryset = queryset.filter(
            Q(title__icontains=search_query) | Q(description__icontains=search_query)
        )
    topics = queryset.distinct().order_by(sort_by)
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
    topic = (
        Topic.objects.select_related("creator")
        .prefetch_related("categories")
        .filter(id=topic_id)
        .first()
    )

    is_subscribed = False
    user_reaction = None

    if current_user_id is not None:
        is_subscribed = TopicSubscription.objects.filter(topic_id=topic_id, subscriber_id=current_user_id).exists()
        reaction_obj = TopicReaction.objects.filter(topic_id=topic_id, reaction_author_id=current_user_id).first()
        if reaction_obj:
            user_reaction = reaction_obj.reaction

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
    creator = User.objects.filter(id=creator_id).first()
    if not creator:
        raise ValidationError("Автор не найден.")

    if not title or not title.strip():
        raise ValidationError("Заголовок темы не может быть пустым.")

    topic = Topic.objects.create(
        creator=creator,
        title=title.strip(),
        description=description
    )
    if category_ids:
        valid_categories = Category.objects.filter(id__in=category_ids)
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
    topic = Topic.objects.filter(id=topic_id).first()
    if not topic:
        raise ValidationError("Тема не найдена.")

    _check_topic_edit_permission(topic, user_id)

    if title is not None:
        if not title.strip():
            raise ValidationError("Заголовок темы не может быть пустым.")
        topic.title = title.strip()

    if description is not None:
        topic.description = description

    topic.save()

    if category_ids is not None:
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

    user = _check_topic_edit_permission(topic, user_id)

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
        "id": category.id,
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


## Message Attachment Notification ----------------------------------------------------------------------------------------

def _is_image_file(file_obj) -> bool:
    """Определяет по расширению файла, является ли он изображением."""
    ext = os.path.splitext(file_obj.name)[1].lower()
    return ext in IMAGE_EXTENSIONS


def get_topic_messages(topic_id: int, current_user_id: int = None) -> list[dict]:
    """
    Возвращает список всех сообщений в теме с вложениями и оценкой текущего пользователя.
    Для удалённых сообщений (is_deleted=True) скрывает реальный текст и файлы.
    """
    messages = (
        Message.objects
        .filter(topic_id=topic_id)
        .select_related("sender", "parent", "parent__sender")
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
            "parent_author": (
                msg.parent.sender.username
                if msg.parent and msg.parent.sender
                else None
            ),
            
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
        parent=parent_msg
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
        "parent_id": message.parent_id,
        "is_edited": message.is_edited,
        "is_deleted": message.is_deleted,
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

    if message.is_deleted:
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
    Мягкое удаление сообщения: ставит is_deleted=True и уменьшает replies_count темы.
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
    message.save(update_fields=["is_deleted"])

    Topic.objects.filter(id=message.topic_id).update(
        replies_count=Case(
            When(replies_count__gt=0, then=F("replies_count") - 1),
            default=0
        )
    )

    return True


##  Reactions Subscriptions--------------------------------------------------------------------------------------------

@transaction.atomic
def rate_topic(topic_id: int, user_id: int, value: float) -> dict:
    """
    Создаёт или обновляет оценку темы (от 0.0 до 5.0 с шагом 0.5)
    и пересчитывает средний рейтинг в модели Topic.
    """
    valid_scores = {choice[0] for choice in TopicReaction.REACTION_CHOICES}
    if value not in valid_scores:
        raise ValidationError("Недопустимая оценка. Разрешены значения от 0.0 до 5.0 с шагом 0.5.")

    topic = Topic.objects.filter(id=topic_id).first()
    if not topic:
        raise ValidationError("Тема не найдена.")

    if not User.objects.filter(id=user_id).exists():
        raise ValidationError("Пользователь не найден.")

    TopicReaction.objects.update_or_create(
        topic_id=topic_id,
        reaction_author_id=user_id,
        defaults={"reaction": value}
    )

    stats = TopicReaction.objects.filter(topic_id=topic_id).aggregate(
        avg_rating=Avg("reaction"),
        votes_count=Count("id")
    )
    new_rating = round(stats["avg_rating"], 2) if stats["avg_rating"] is not None else 0.0

    topic.rating = new_rating
    topic.save(update_fields=["rating"])

    return {
        "topic_id": topic.id,
        "new_rating": new_rating,
        "user_reaction": value,
        "votes_count": stats["votes_count"],
    }


@transaction.atomic
def rate_message(message_id: int, user_id: int, value: float) -> dict:
    """
    Создаёт или обновляет оценку сообщения (от 0.0 до 5.0 с шагом 0.5)
    и пересчитывает средний рейтинг в модели Message.
    """
    valid_scores = {choice[0] for choice in MessageReaction.REACTION_CHOICES}
    if value not in valid_scores:
        raise ValidationError("Недопустимая оценка. Разрешены значения от 0.0 до 5.0 с шагом 0.5.")

    message = Message.objects.filter(id=message_id).first()
    if not message:
        raise ValidationError("Сообщение не найдено.")

    if message.is_deleted:
        raise ValidationError("Нельзя оценивать удалённое сообщение.")

    if not User.objects.filter(id=user_id).exists():
        raise ValidationError("Пользователь не найден.")

    MessageReaction.objects.update_or_create(
        message_id=message_id,
        reaction_author_id=user_id,
        defaults={"reaction": value}
    )

    stats = MessageReaction.objects.filter(message_id=message_id).aggregate(
        avg_rating=Avg("reaction"),
        votes_count=Count("id")
    )
    new_rating = round(stats["avg_rating"], 2) if stats["avg_rating"] is not None else 0.0

    message.rating = new_rating
    message.save(update_fields=["rating"])

    return {
        "message_id": message.id,
        "new_rating": new_rating,
        "user_reaction": value,
        "votes_count": stats["votes_count"],
    }


def toggle_topic_subscription(topic_id: int, user_id: int) -> dict:
    """
    Переключает подписку пользователя на тему:
    если подписка есть — удаляет её, если нет — создаёт.
    """
    if not Topic.objects.filter(id=topic_id).exists():
        raise ValidationError("Тема не найдена.")

    if not User.objects.filter(id=user_id).exists():
        raise ValidationError("Пользователь не найден.")

    subscription = TopicSubscription.objects.filter(
        topic_id=topic_id,
        subscriber_id=user_id
    ).first()

    if subscription:
        subscription.delete()
        is_subscribed = False
    else:
        TopicSubscription.objects.create(
            topic_id=topic_id,
            subscriber_id=user_id
        )
        is_subscribed = True

    return {
        "topic_id": topic_id,
        "is_subscribed": is_subscribed,
    }


def get_user_subscriptions(user_id: int) -> list[dict]:
    """
    Возвращает список тем, на которые подписан пользователь (от новых подписок к старым).
    """
    subscriptions = (
        TopicSubscription.objects
        .filter(subscriber_id=user_id)
        .select_related("topic", "topic__creator")
        .prefetch_related("topic__categories")
        .order_by("-created_at")
    )

    return [
        {
            "subscription_id": sub.id,
            "subscribed_at": sub.created_at.strftime("%Y-%m-%d %H:%M"),
            "topic": {
                "id": sub.topic.id,
                "title": sub.topic.title,
                "status": sub.topic.status,
                "creator_username": (
                    sub.topic.creator.username
                    if sub.topic.creator
                    else "Удалённый пользователь"
                ),
                "categories": [cat.title for cat in sub.topic.categories.all()],
                "views_count": sub.topic.views_count,
                "replies_count": sub.topic.replies_count,
                "rating": round(sub.topic.rating, 2),
                "created_at": sub.topic.created_at.strftime("%Y-%m-%d %H:%M"),
            },
        }
        for sub in subscriptions
    ]


## Notifications ------------------------------------------------------------------------

def get_user_notifications(user_id: int, unread_only: bool = False) -> dict:
    """
    Возвращает список уведомлений пользователя и общее количество непрочитанных
    """
    queryset = (
        Notification.objects
        .filter(recipient_id=user_id)
        .select_related("topic", "message", "message__sender")
        .order_by("-created_at")
    )

    unread_count = queryset.filter(is_read=False).count()

    if unread_only:
        queryset = queryset.filter(is_read=False)

    notifications_list = [
        {
            "id": notif.id,
            "topic_id": notif.topic_id,
            "topic_title": notif.topic.title,
            "message_id": notif.message_id,
            "sender_username": (
                notif.message.sender.username
                if notif.message.sender
                else "Удалённый пользователь"
            ),
            "message_preview": (
                "Сообщение удалено"
                if notif.message.is_deleted
                else notif.message.text[:80]
            ),
            "is_read": notif.is_read,
            "created_at": notif.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for notif in queryset
    ]

    return {
        "unread_count": unread_count,
        "notifications": notifications_list,
    }


def mark_notification_read(notification_id: int, user_id: int) -> bool:
    """
    Отмечает одно конкретное уведомление как прочитанное (с проверкой владельца).
    """
    updated = Notification.objects.filter(
        id=notification_id,
        recipient_id=user_id
    ).update(is_read=True)

    if not updated:
        raise ValidationError("Уведомление не найдено или недоступно.")

    return True


def mark_all_notifications_read(user_id: int) -> int:
    """
    Отмечает все непрочитанные уведомления пользователя как прочитанные.
    Возвращает количество обновлённых записей.
    """
    return Notification.objects.filter(
        recipient_id=user_id,
        is_read=False
    ).update(is_read=True)


## Personal Chats Messages ---------------------------------------------------------------------------------

def get_or_create_chat(user_a_id: int, user_b_id: int) -> dict:
    """
    Возвращает существующий или создаёт новый личный чат между двумя пользователями.
    Автоматически ставит меньший ID в user1, а больший — в user2 (для CheckConstraint).
    """
    if user_a_id == user_b_id:
        raise ValidationError("Нельзя создать личный чат с самим собой.")

    user_a = User.objects.filter(id=user_a_id).first()
    user_b = User.objects.filter(id=user_b_id).first()

    if not user_a or not user_b:
        raise ValidationError("Один из пользователей не найден.")

    user1, user2 = (user_a, user_b) if user_a.id < user_b.id else (user_b, user_a)
    companion = user_b

    chat, _ = Chat.objects.get_or_create(user1=user1, user2=user2)

    return {
        "chat_id": chat.id,
        "companion_id": companion.id,
        "companion_username": companion.username,
        "companion_avatar": (
            companion.profile_photo_path.url
            if companion.profile_photo_path
            else None
        ),
    }


def get_user_chats(user_id: int) -> list[dict]:
    """
    Возвращает список всех диалогов пользователя с информацией о собеседнике,
    последнем сообщении и количестве непрочитанных входящих сообщений.
    """
    chats = (
        Chat.objects
        .filter(Q(user1_id=user_id) | Q(user2_id=user_id))
        .select_related("user1", "user2")
        .prefetch_related(
            Prefetch("messages", queryset=PersonalMessage.objects.order_by("created_at"))
        )
        .annotate(
            unread_count=Count(
                "messages",
                filter=Q(messages__is_read=False) & ~Q(messages__sender_id=user_id)
            )
        )
        .order_by("-id")
    )
    min_dt = datetime.min.replace(tzinfo=dt_timezone.utc)
    result = []
    for chat in chats:
        companion = chat.user2 if chat.user1_id == user_id else chat.user1
        all_msgs = list(chat.messages.all())
        last_msg = all_msgs[-1] if all_msgs else None

        result.append({
            "_sort_dt": last_msg.created_at if last_msg else min_dt,
            "chat_id": chat.id,
            "companion_id": companion.id,
            "companion_username": companion.username,
            "companion_avatar": (
                companion.profile_photo_path.url
                if companion.profile_photo_path
                else None
            ),
            "unread_count": chat.unread_count,
            "last_message": {
                "text": last_msg.text[:60],
                "sender_id": last_msg.sender_id,
                "created_at": last_msg.created_at.strftime("%Y-%m-%d %H:%M"),
            } if last_msg else None,
        })

    result.sort(key=lambda x: x["_sort_dt"], reverse=True)

    for item in result:
        del item["_sort_dt"]
    return result


@transaction.atomic
def get_chat_messages(chat_id: int, user_id: int) -> list[dict]:
    """
    Возвращает историю сообщений в личном чате и автоматически помечает
    все входящие сообщения собеседника как прочитанные (is_read=True).
    """
    chat = Chat.objects.filter(id=chat_id).first()
    if not chat:
        raise ValidationError("Чат не найден.")

    if user_id not in (chat.user1_id, chat.user2_id):
        raise PermissionDenied("У вас нет доступа к этому чату.")

    PersonalMessage.objects.filter(
        chat_id=chat_id,
        is_read=False
    ).exclude(sender_id=user_id).update(is_read=True)

    messages = (
        PersonalMessage.objects
        .filter(chat_id=chat_id)
        .select_related("sender")
        .prefetch_related("attachments")
        .order_by("created_at")
    )

    return [
        {
            "id": msg.id,
            "text": msg.text,
            "sender_id": msg.sender_id,
            "sender_username": msg.sender.username,
            "is_read": msg.is_read,
            "attachments": [
                {
                    "id": att.id,
                    "url": att.file.url,
                    "is_image": att.is_image,
                }
                for att in msg.attachments.all()
            ],
            "created_at": msg.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for msg in messages
    ]


@transaction.atomic
def send_personal_message(
    chat_id: int,
    sender_id: int,
    text: str,
    files: list = None
) -> dict:
    """
    Отправляет личное сообщение в чат (опционально с прикреплёнными файлами).
    """
    chat = Chat.objects.filter(id=chat_id).first()
    if not chat:
        raise ValidationError("Чат не найден.")

    if sender_id not in (chat.user1_id, chat.user2_id):
        raise PermissionDenied("Вы не являетесь участником этого чата.")

    if (not text or not text.strip()) and not files:
        raise ValidationError("Сообщение не может быть пустым без прикреплённых файлов.")

    sender = User.objects.get(id=sender_id)

    msg = PersonalMessage.objects.create(
        chat=chat,
        sender=sender,
        text=text.strip() if text else ""
    )

    attachments_data = []
    if files:
        for f in files:
            att = Attachment.objects.create(
                personal_message=msg,
                file=f,
                is_image=_is_image_file(f)
            )
            attachments_data.append({
                "id": att.id,
                "url": att.file.url,
                "is_image": att.is_image,
            })

    return {
        "id": msg.id,
        "text": msg.text,
        "sender_id": sender.id,
        "sender_username": sender.username,
        "is_read": msg.is_read,
        "attachments": attachments_data,
        "created_at": msg.created_at.strftime("%Y-%m-%d %H:%M"),
    }