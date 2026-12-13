import random

from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.mail import send_mail
from django.db.models import Count, Q
from .models import *



## User functions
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
                filter=Q(messages__is_delited=False),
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