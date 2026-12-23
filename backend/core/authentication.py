from rest_framework.authentication import SessionAuthentication


class SessionAuth(SessionAuthentication):
    """جلسة Django، والرد 401 لا 403 حين لا جلسة، فتحوّل الواجهة إلى الدخول."""

    def authenticate_header(self, request) -> str:
        return 'Session realm="api"'


def _register_schema_extension() -> None:
    from drf_spectacular.extensions import OpenApiAuthenticationExtension

    class SessionAuthScheme(OpenApiAuthenticationExtension):
        target_class = "core.authentication.SessionAuth"
        name = "session"

        def get_security_definition(self, auto_schema):
            return {"type": "apiKey", "in": "cookie", "name": "sessionid"}

    return SessionAuthScheme


_register_schema_extension()
