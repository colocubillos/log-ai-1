from app.utils.pii import redact_for_logging, mask_email


def test_redact_removes_restricted_fields():
    data = {"email": "jeet@example.com", "display_name": "Jeet", "calories": 500}
    result = redact_for_logging(data)
    assert result["email"] == "***REDACTED***"
    assert result["display_name"] == "***REDACTED***"
    assert result["calories"] == 500


def test_redact_handles_empty_dict():
    assert redact_for_logging({}) == {}


def test_mask_email():
    assert mask_email("jeet@gmail.com") == "j***@gmail.com"


def test_mask_email_single_char():
    assert mask_email("a@b.com") == "a***@b.com"
