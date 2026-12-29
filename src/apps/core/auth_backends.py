from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

User = get_user_model()


class EmailAuthenticationBackend(ModelBackend):
    """Autentica usuários de gestão por e-mail (case-insensitive) e senha."""

    def authenticate(self, request, username=None, password=None, email=None, **kwargs):
        login_email = (email or username or "").strip().lower()
        if not login_email or not password:
            return None
        try:
            user = User.objects.get(email__iexact=login_email)
        except (User.DoesNotExist, User.MultipleObjectsReturned):
            # Mitiga timing attack executando hash dummy
            User().set_password(password)
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
