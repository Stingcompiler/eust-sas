from django.core.exceptions import ValidationError


class MixedCharactersValidator:
    """كلمة مرور قوية (القسم 3.2): حروف وأرقام معاً."""

    def validate(self, password: str, user=None) -> None:
        has_letter = any(ch.isalpha() for ch in password)
        has_digit = any(ch.isdigit() for ch in password)
        if not (has_letter and has_digit):
            raise ValidationError(
                "كلمة المرور يجب أن تجمع حروفاً وأرقاماً.", code="password_not_mixed"
            )

    def get_help_text(self) -> str:
        return "كلمة المرور تجمع حروفاً وأرقاماً."
