from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.contrib.auth import get_user_model

class CustomSocialAccountAdapter(DefaultSocialAccountAdapter):
    def pre_social_login(self, request, sociallogin):
        if sociallogin.is_existing:
            return


        email = sociallogin.account.extra_data.get('email')


        if not email and sociallogin.email_addresses:
            for em in sociallogin.email_addresses:
                if em.verified:
                    email = em.email
                    break
            if not email:
                email = sociallogin.email_addresses[0].email

        if email:
            User = get_user_model()
            try:
                existing_user = User.objects.get(email=email)
                sociallogin.connect(request, existing_user)
            except User.DoesNotExist:
                pass

        return super().pre_social_login(request, sociallogin)