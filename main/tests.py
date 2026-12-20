
import shutil
import tempfile
from datetime import timedelta
from urllib.parse import urlparse, parse_qs
from allauth.socialaccount.adapter import get_adapter
from django.contrib.auth.models import AnonymousUser
from django.core import mail
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import  override_settings
from django.utils import timezone

from main import services
from main.models import PasswordResetCode
from unittest.mock import patch, MagicMock
from django.test import TestCase, RequestFactory
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.messages.middleware import MessageMiddleware
from allauth.socialaccount.models import SocialApp, SocialAccount, SocialLogin
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
from allauth.socialaccount.helpers import complete_social_login
from main.models import User

TEMP_MEDIA_ROOT = tempfile.mkdtemp()


TEST_PROVIDERS = {
    "google": {
        "SCOPE": ["profile", "email"],
        "AUTH_PARAMS": {"access_type": "online"},
        "APP": {
            "client_id": "fake-client-id",
            "secret": "fake-secret",
            "key": "",
        },
    }
}

@override_settings(SOCIALACCOUNT_PROVIDERS=TEST_PROVIDERS, SOCIALACCOUNT_LOGIN_ON_GET=True)
class GoogleAuthTests(TestCase):
    def test_google_registration_and_login(self):
        # 1. Инициируем вход — allauth генерирует валидный state и редиректит на Google
        init_response = self.client.get("/accounts/google/login/")
        self.assertEqual(init_response.status_code, 302)

        parsed_url = urlparse(init_response.url)
        state = parse_qs(parsed_url.query)["state"][0]

        google_user_data = {
            "id": "109876543210987654321",
            "email": "ivan.petrov@gmail.com",
            "verified_email": True,
            "name": "Ivan Petrov",
        }

        # 2. Создаём функцию-заглушку для complete_login, которая подставляет реальный provider из adapter
        def fake_complete_login(request, app, token, **kwargs):
            provider = get_adapter(request).get_provider(request, provider="google")
            return SocialLogin(
                provider=provider,
                user=User(email="ivan.petrov@gmail.com", username="ivan_petrov"),
                account=SocialAccount(
                    provider="google",
                    uid=google_user_data["id"],
                    extra_data=google_user_data,
                ),
            )

        # 3. Подменяем обмен кода на токен и complete_login
        with (
            patch(
                "allauth.socialaccount.providers.oauth2.client.OAuth2Client.get_access_token",
                return_value={"access_token": "fake_token"},
            ),
            patch.object(GoogleOAuth2Adapter, "complete_login", side_effect=fake_complete_login),
        ):
            response = self.client.get(
                "/accounts/google/login/callback/",
                {"code": "fake_auth_code", "state": state},
            )

        # 4. Проверяем успешный редирект (302)
        self.assertEqual(response.status_code, 302)

        # 5. Проверяем создание пользователя в БД и привязку Google
        created_user = User.objects.filter(email="ivan.petrov@gmail.com").first()
        self.assertIsNotNone(created_user)
        self.assertEqual(created_user.role, "user")
        self.assertTrue(
            SocialAccount.objects.filter(user=created_user, provider="google").exists()
        )
        self.assertEqual(int(self.client.session["_auth_user_id"]), created_user.id)


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class ForumServicesTests(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.user_data = services.register_user("alex", "alex@example.com", "StrongPass123")
        self.user = User.objects.get(id=self.user_data["id"])

        self.other_data = services.register_user("maria", "maria@example.com", "StrongPass123")
        self.other_user = User.objects.get(id=self.other_data["id"])

        self.mod_user = User.objects.create_user(
            username="mod", email="mod@example.com", password="StrongPass123", role="moderator"
        )
        self.admin_user = User.objects.create_user(
            username="admin", email="admin@example.com", password="StrongPass123", role="admin"
        )

    # 1. Тесты пользователей и сброса пароля -----------------------------------------------

    def test_user_registration_and_auth(self):

        with self.assertRaises(ValidationError):
            services.register_user("alex", "new@example.com", "Pass12345")


        auth_res = services.authenticate_user("alex", "StrongPass123")
        self.assertIsNotNone(auth_res)
        self.assertEqual(auth_res["username"], "alex")


        self.assertIsNone(services.authenticate_user("alex", "WrongPass"))

    def test_update_profile_and_roles(self):
        fake_avatar = SimpleUploadedFile("avatar.png", b"fake_image_bytes", content_type="image/png")
        updated = services.update_user_profile(
            self.user.id, email="alex_new@example.com", avatar_file=fake_avatar
        )
        self.assertEqual(updated["email"], "alex_new@example.com")
        self.assertIsNotNone(updated["profile_photo_url"])


        with self.assertRaises(PermissionDenied):
            services.change_user_role(self.user.id, self.other_user.id, "moderator")

        role_res = services.change_user_role(self.admin_user.id, self.other_user.id, "moderator")
        self.assertEqual(role_res["role"], "moderator")
        self.other_user.refresh_from_db()
        self.assertTrue(self.other_user.is_staff)

    def test_password_reset_flow(self):

        self.assertTrue(services.request_password_reset("alex@example.com"))
        self.assertEqual(len(mail.outbox), 1)

        reset_obj = PasswordResetCode.objects.get(user=self.user)


        with self.assertRaises(ValidationError):
            services.confirm_password_reset("alex@example.com", "000000", "NewPass999")


        self.assertTrue(
            services.confirm_password_reset("alex@example.com", reset_obj.code, "NewPass999")
        )
        self.assertIsNotNone(services.authenticate_user("alex", "NewPass999"))

    def test_password_reset_expired_code(self):
        services.request_password_reset("alex@example.com")
        reset_obj = PasswordResetCode.objects.get(user=self.user)

        PasswordResetCode.objects.filter(id=reset_obj.id).update(
            created_at=timezone.now() - timedelta(minutes=15)
        )
        with self.assertRaises(ValidationError):
            services.confirm_password_reset("alex@example.com", reset_obj.code, "NewPass999")

    # 2. Тесты категорий и тем -------------------------------------------------------------

    def test_categories_and_topics_crud(self):

        with self.assertRaises(PermissionDenied):
            services.create_category(self.user.id, "Python")

        cat1 = services.create_category(self.mod_user.id, "Python")
        cat2 = services.create_category(self.admin_user.id, "Django")
        self.assertEqual(len(services.get_all_categories()), 2)


        topic = services.create_topic(
            creator_id=self.user.id,
            title="Как настроить Docker?",
            description="Нужна помощь с compose",
            category_ids=[cat1["id"], cat2["id"]]
        )
        self.assertEqual(len(topic["categories"]), 2)

        found = services.get_topics(category_ids=[cat1["id"], cat2["id"]], search_query="docker")
        self.assertEqual(len(found), 1)


        detail = services.get_topic_detail(topic["id"], current_user_id=self.other_user.id)
        self.assertEqual(detail["views_count"], 1)


        with self.assertRaises(PermissionDenied):
            services.change_topic_status(topic["id"], self.user.id, "pinned")

        pinned = services.change_topic_status(topic["id"], self.mod_user.id, "pinned")
        self.assertEqual(pinned["status"], "pinned")


        updated = services.update_topic(topic["id"], self.user.id, category_ids=[])
        self.assertEqual(updated["categories"], [])


        self.assertTrue(services.delete_category(self.admin_user.id, cat2["id"]))
        self.assertTrue(services.delete_topic(topic["id"], self.user.id))

    # 3. Тесты сообщений, вложений, подписок и уведомлений ---------------------------------

    def test_messages_attachments_and_notifications(self):
        topic = services.create_topic(self.user.id, "Обсуждение БД", "SQLite vs Postgres")

        sub_res = services.toggle_topic_subscription(topic["id"], self.other_user.id)
        self.assertTrue(sub_res["is_subscribed"])
        self.assertEqual(len(services.get_user_subscriptions(self.other_user.id)), 1)

        fake_doc = SimpleUploadedFile("scheme.pdf", b"%PDF-1.4...", content_type="application/pdf")
        msg = services.create_message(
            topic_id=topic["id"],
            sender_id=self.user.id,
            text="Вот схема базы данных",
            files=[fake_doc]
        )
        self.assertEqual(len(msg["attachments"]), 1)
        self.assertFalse(msg["attachments"][0]["is_image"])

        maria_notifs = services.get_user_notifications(self.other_user.id)
        self.assertEqual(maria_notifs["unread_count"], 1)
        self.assertEqual(services.get_user_notifications(self.user.id)["unread_count"], 0)

        notif_id = maria_notifs["notifications"][0]["id"]
        self.assertTrue(services.mark_notification_read(notif_id, self.other_user.id))
        self.assertEqual(services.get_user_notifications(self.other_user.id)["unread_count"], 0)

        edited = services.update_message(msg["id"], self.user.id, "Обновлённый текст")
        self.assertTrue(edited["is_edited"])

        self.assertTrue(services.delete_message(msg["id"], self.mod_user.id))
        msgs_in_topic = services.get_topic_messages(topic["id"])
        self.assertEqual(msgs_in_topic[0]["text"], "Сообщение удалено")
        self.assertEqual(msgs_in_topic[0]["attachments"], [])

    # 4. Тесты оценок  -----------------------------------------------------------

    def test_ratings_calculation(self):
        topic = services.create_topic(self.user.id, "Оцените проект", "Описание")
        msg = services.create_message(topic["id"], self.user.id, "Первый комментарий")


        services.rate_topic(topic["id"], self.user.id, 4.0)
        res_topic = services.rate_topic(topic["id"], self.other_user.id, 5.0)
        self.assertEqual(res_topic["new_rating"], 4.5)

        res_msg = services.rate_message(msg["id"], self.other_user.id, 3.5)
        self.assertEqual(res_msg["new_rating"], 3.5)


        with self.assertRaises(ValidationError):
            services.rate_topic(topic["id"], self.user.id, 4.2)

    # 5. Тесты личных чатов ----------------------------------------------------------------

    def test_personal_chats_and_messages(self):

        with self.assertRaises(ValidationError):
            services.get_or_create_chat(self.user.id, self.user.id)


        chat_info = services.get_or_create_chat(self.other_user.id, self.user.id)
        chat_id = chat_info["chat_id"]


        same_chat = services.get_or_create_chat(self.user.id, self.other_user.id)
        self.assertEqual(chat_id, same_chat["chat_id"])


        services.send_personal_message(chat_id, self.user.id, "Привет, Мария!")


        maria_chats = services.get_user_chats(self.other_user.id)
        self.assertEqual(len(maria_chats), 1)
        self.assertEqual(maria_chats[0]["unread_count"], 1)

        with self.assertRaises(PermissionDenied):
            services.get_chat_messages(chat_id, self.mod_user.id)

        history = services.get_chat_messages(chat_id, self.other_user.id)
        self.assertEqual(len(history), 1)
        self.assertTrue(history[0]["is_read"])

        self.assertEqual(services.get_user_chats(self.other_user.id)[0]["unread_count"], 0)