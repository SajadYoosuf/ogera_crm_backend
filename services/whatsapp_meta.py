"""
Meta WhatsApp Cloud API client: one call per Graph endpoint, always with one tenant's credentials.

Ported from wacrm `src/lib/whatsapp/meta-api.ts` (MIT, © 2026 Arnas Donauskas). Phase 1 ports only
what sending needs: the error type, the recipient rule, text and template sends. Media, reactions,
upload and phone health follow in later phases, in this file.

Differences from wacrm, on purpose:
  - Credentials come from a WhatsAppCredentials object (this tenant's whatsapp_config row, see
    whatsapp_config_service.get_credentials), not from a Supabase row. There is no account_id: the
    tenant is the schema the caller's session already points at.
  - The Graph version is the tenant's saved api_version, not a constant.
  - A network failure is raised as MetaApiError too (http_status 0), so callers handle one type.
  - Keyword-only arguments play the role of wacrm's single options object: a swapped
    phone_number_id / access_token fails at the call, not at Meta.
"""
import re
from dataclasses import dataclass

import httpx

from services.whatsapp_config_service import WhatsAppCredentials

TIMEOUT = 10.0

# A business-scoped user id (BSUID), the id Meta gives a sender who uses a WhatsApp username
# instead of a phone number. Same pattern as wacrm `wa-identity.ts`.
_BSUID_PATTERN = re.compile(r"^[A-Za-z]{2}\.(?:ENT\.)?[A-Za-z0-9]{4,}$")


def is_business_scoped_user_id(value: str | None) -> bool:
    return bool(value) and bool(_BSUID_PATTERN.match(value.strip()))


@dataclass
class MetaSendResult:
    message_id: str


class MetaApiError(Exception):
    """
    A Graph API failure with Meta's structured envelope kept.

    `message` is Meta's error.message (or the fallback when the body is not JSON). The other fields
    say why the call failed and are what Meta support asks for (fbtrace_id).
    """

    def __init__(
        self,
        message: str,
        *,
        http_status: int,
        code: int | None = None,
        subcode: int | None = None,
        type: str | None = None,
        fbtrace_id: str | None = None,
        details: str | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.code = code
        self.subcode = subcode
        self.type = type
        self.fbtrace_id = fbtrace_id
        # error.error_data.details: WhatsApp endpoints put the useful text here.
        self.details = details


def read_meta_error(response: httpx.Response, fallback: str) -> MetaApiError:
    """Turn a failed Graph response into a MetaApiError without raising it."""
    message = fallback
    envelope: dict = {}
    try:
        data = response.json()
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            envelope = data["error"]
        if envelope.get("message"):
            message = envelope["message"]
    except ValueError:
        pass  # body was not JSON: keep the fallback
    error_data = envelope.get("error_data") or {}
    return MetaApiError(
        message,
        http_status=response.status_code,
        code=envelope.get("code") if isinstance(envelope.get("code"), int) else None,
        subcode=envelope.get("error_subcode") if isinstance(envelope.get("error_subcode"), int) else None,
        type=envelope.get("type"),
        fbtrace_id=envelope.get("fbtrace_id"),
        details=error_data.get("details") if isinstance(error_data, dict) else None,
    )


def recipient_fields(to: str) -> dict:
    """
    Who the message goes to. A phone number goes in `to`; a BSUID goes in `recipient`.
    The two are never ambiguous: a cleaned phone number is digits only, a BSUID has a
    two-letter prefix and a dot.
    """
    if is_business_scoped_user_id(to):
        return {"recipient": to.strip()}
    return {"recipient_type": "individual", "to": to}


def _post_message(creds: WhatsAppCredentials, body: dict) -> MetaSendResult:
    url = f"{creds.base_url}/{creds.phone_number_id}/messages"
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.post(
                url,
                json=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {creds.access_token}"},
            )
    except httpx.HTTPError as exc:
        raise MetaApiError("Could not reach Meta. Try again in a moment.", http_status=0) from exc
    if response.status_code < 200 or response.status_code >= 300:
        raise read_meta_error(response, f"Meta API error: {response.status_code}")
    data = response.json()
    return MetaSendResult(message_id=data["messages"][0]["id"])


def send_text_message(
    *, creds: WhatsAppCredentials, to: str, text: str, context_message_id: str | None = None
) -> MetaSendResult:
    """
    Send a free-form text. Meta accepts it only inside the 24-hour customer service window.
    `context_message_id` (the wamid being replied to) makes WhatsApp show it as a quoted reply.
    """
    body: dict = {"messaging_product": "whatsapp", **recipient_fields(to), "type": "text", "text": {"body": text}}
    if context_message_id:
        body["context"] = {"message_id": context_message_id}
    return _post_message(creds, body)


def send_reaction_message(
    *, creds: WhatsAppCredentials, to: str, message_id: str, emoji: str
) -> MetaSendResult:
    """
    Set (or clear) the agent's emoji on a message. Pass an empty string to remove the existing reaction.
    Meta requires the target message's wamid and the recipient's phone number.
    """
    body: dict = {
        "messaging_product": "whatsapp",
        **recipient_fields(to),
        "type": "reaction",
        "reaction": {"message_id": message_id, "emoji": emoji},
    }
    return _post_message(creds, body)


def send_template_message(
    *,
    creds: WhatsAppCredentials,
    to: str,
    template_name: str,
    language: str = "en_US",
    params: list[str] | None = None,
    components: list[dict] | None = None,
    context_message_id: str | None = None,
) -> MetaSendResult:
    """
    Send an approved template. Required outside the 24-hour window and for the first message.

    Two ways to call it, as in wacrm:
      - `params`: body variables only (wacrm's legacy path).
      - `components`: the full components list (header media, body, buttons), already built.
        wacrm builds it from the template row with buildSendComponents; that builder is ported with
        the template picker in Phase 4. `components` wins when both are given.
    """
    template: dict = {"name": template_name, "language": {"code": language}}
    if components:
        template["components"] = components
    elif params:
        template["components"] = [
            {"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in params]}
        ]
    body: dict = {"messaging_product": "whatsapp", **recipient_fields(to), "type": "template", "template": template}
    if context_message_id:
        body["context"] = {"message_id": context_message_id}
    return _post_message(creds, body)
