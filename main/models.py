from datetime import  timedelta
from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import AbstractUser
from django.conf import settings
from django.utils import timezone

class User(AbstractUser):
    ROLE_CHOICES=[
        ("user","пользователь"),
        ("moderator", "модератор"),
        ("admin", "админ")
    ]
    email=models.EmailField(unique=True)
    profile_photo_path = models.ImageField(upload_to='profile_photo/',blank=True,null=True)
    role=models.CharField(max_length=15,choices=ROLE_CHOICES,default="user",verbose_name="Роль")

class Category(models.Model):
    title = models.CharField(max_length=40, verbose_name="Категория")

    def __str__(self):
        return self.title

class Topic(models.Model):
    STATUS_CHOICES = [
        ("open", "Открыта"),
        ("closed", "Закрыта"),
        ("pinned", "Закреплена"),
    ]
    title = models.CharField(max_length=200, verbose_name="Заголовок")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="open",verbose_name="Статус темы")
    description=models.TextField(blank=True,verbose_name="Описание")
    created_at=models.DateTimeField(auto_now_add=True,verbose_name="Дата создания")
    creator=models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="topics",
        null=True,
        verbose_name="id создателя")
    categories = models.ManyToManyField(Category, related_name="topics", blank=True, verbose_name="Категории")
    views_count =models.IntegerField(default=0)
    replies_count=models.IntegerField(default=0)
    rating=models.FloatField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(views_count__gte=0) & models.Q(replies_count__gte=0),
                name='topic_counts_non_negative'
            ),
        ]


    def __str__(self):
        return self.title

class Message(models.Model):
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="messages",
        null=True,
        verbose_name="Автор сообщения")
    topic=models.ForeignKey(
        Topic,
        related_name="messages",
        on_delete=models.CASCADE,
        verbose_name="Тема")
    parent=models.ForeignKey(
        'self',
        null=True,
        blank=True,
        related_name="replies",
        on_delete=models.SET_NULL,
        verbose_name="Ответ на сообщение")
    text=models.TextField(verbose_name="Текст сообщения")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")
    is_edited=models.BooleanField(default=False, verbose_name="Редактировалось")
    is_deleted=models.BooleanField(default=False, verbose_name="Удалено")
    rating = models.FloatField(default=0)
    def __str__(self):
        return self.text[:50]

class Chat(models.Model):
    user1 = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chats_as_user1",
        verbose_name="Участник личной переписки")
    user2 = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chats_as_user2",
        verbose_name="Участник личной переписки")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user1', 'user2'], name='unique_chat_users'),
            models.CheckConstraint(
                condition=models.Q(user1__lt=models.F('user2')),
                name='chat_user1_lt_user2'
            ),
        ]
    def __str__(self):
        return f"{self.user1} — {self.user2}"

class PersonalMessage(models.Model):
    chat=models.ForeignKey(
        Chat,
        on_delete=models.CASCADE,
        related_name="messages",
        verbose_name="Чат")
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="personal_messages",
        verbose_name="Автор сообщения")
    text = models.TextField(verbose_name="Текст сообщения")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")
    is_read = models.BooleanField(default=False, verbose_name="Прочитано")
    def __str__(self):
        return self.text[:50]

class Attachment(models.Model):
    message=models.ForeignKey(
        Message,
        on_delete=models.CASCADE,
        related_name="attachments",
        null=True,
        blank=True,
        verbose_name="Прикреплённые файлы на форуме")
    personal_message = models.ForeignKey(
        PersonalMessage,
        on_delete=models.CASCADE,
        related_name="attachments",
        null=True,
        blank=True,
        verbose_name="Прикреплённые файлы в личном сообщении"
    )
    file=models.FileField(upload_to='attachments/', verbose_name="Файл")
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата загрузки")
    is_image = models.BooleanField(default=False, verbose_name="Изображение")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                        (models.Q(message__isnull=False) & models.Q(personal_message__isnull=True)) |
                        (models.Q(message__isnull=True) & models.Q(personal_message__isnull=False))
                ),
                name="attachment_single_target"
            )
        ]

    def clean(self):
        if bool(self.message) == bool(self.personal_message):
            raise ValidationError(
                "Файл должен быть прикреплён строго к одному объекту: либо к сообщению форума, либо к личному сообщению.")


    def __str__(self):
        if self.message:
            return f"Файл к сообщению #{self.message.id}"
        return f"Файл к личному сообщению #{self.personal_message.id}"

class MessageReaction(models.Model):
    REACTION_CHOICES = [
        (0.0, "0"),
        (0.5, "0.5"),
        (1.0, "1"),
        (1.5, "1.5"),
        (2.0, "2"),
        (2.5, "2.5"),
        (3.0, "3"),
        (3.5, "3.5"),
        (4.0, "4"),
        (4.5, "4.5"),
        (5.0, "5")
    ]
    message = models.ForeignKey(
        Message,
        on_delete=models.CASCADE,
        related_name="reactions",
        verbose_name="Сообщение"
    )
    reaction=models.FloatField(choices=REACTION_CHOICES,verbose_name="Оценка")
    reaction_author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="message_reactions",
        verbose_name="Автор реакции")
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['reaction_author', 'message'],
                name='unique_user_message_reaction'
            )
        ]

    def __str__(self):
        return f"{self.reaction_author} оценил сообщение #{self.message.id} на {self.reaction}"

class TopicReaction(models.Model):
    REACTION_CHOICES = [
        (0.0, "0"),
        (0.5, "0.5"),
        (1.0, "1"),
        (1.5, "1.5"),
        (2.0, "2"),
        (2.5, "2.5"),
        (3.0, "3"),
        (3.5, "3.5"),
        (4.0, "4"),
        (4.5, "4.5"),
        (5.0, "5")
    ]
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name="reactions",
        verbose_name="Тема"
    )
    reaction=models.FloatField(choices=REACTION_CHOICES,verbose_name="Оценка")
    reaction_author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="topic_reactions",
        verbose_name="Автор реакции")
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['reaction_author', 'topic'],
                name='unique_user_topic_reaction'
            )
        ]

    def __str__(self):
        return f"{self.reaction_author} оценил тему #{self.topic.id} на {self.reaction}"

class TopicVote(models.Model):
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name="votes",
        verbose_name="Тема",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="topic_votes",
        verbose_name="Пользователь",
    )
    value = models.SmallIntegerField(
        choices=[(1, "▲"), (-1, "▼")],
        verbose_name="Голос",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "topic"], name="unique_user_topic_vote"),
            models.CheckConstraint(condition=models.Q(value__in=[1, -1]), name="topic_vote_value_valid"),
        ]

    def __str__(self):
        return f"{self.user} → тема #{self.topic_id}: {self.value}"

class TopicSubscription(models.Model):
    subscriber = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="topic_subscriptions",
        verbose_name="Подписавшийся пользователь")
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name="topic_subscriptions",
        verbose_name="Тема"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['topic', 'subscriber'], name='unique_topic_subscriber')
        ]

    def __str__(self):
        return f"{self.subscriber} подписан на «{self.topic}»"

class Notification(models.Model):
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="Уведомление пользователя")
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name="topic_notifications",
        verbose_name="Тема")
    message = models.ForeignKey(
        Message,
        on_delete=models.CASCADE,
        verbose_name="Сообщение уведомления")
    is_read = models.BooleanField(default=False, verbose_name="Прочитано")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")

    def __str__(self):
        return f"Уведомление для {self.recipient} по теме «{self.topic}»"

class PasswordResetCode(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reset_codes",
        verbose_name="Пользователь"
    )
    code = models.CharField(max_length=6, verbose_name="Код подтверждения")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создан")

    def is_valid(self) -> bool:
        # Код действителен 10 минут
        return timezone.now() <= self.created_at + timedelta(minutes=10)

    def __str__(self):
        return f"Код {self.code} для {self.user.email}"