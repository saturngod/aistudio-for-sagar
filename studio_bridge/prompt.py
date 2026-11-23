"""Turns an OpenAI-style messages list into the single text pasted into AI Studio."""

from typing import Any

ROLE_LABELS = {"system": "System instructions", "developer": "System instructions", "user": "User", "assistant": "Assistant"}


class UnsupportedMessageError(ValueError):
    """Raised for request content the bridge cannot forward (for example images)."""


def message_text(content: Any) -> str:
    """Return plain text from a message `content` field (string or list of parts)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                chunks.append(str(part.get("text", "")))
            elif isinstance(part, dict) and part.get("type") in ("image_url", "input_audio", "file"):
                raise UnsupportedMessageError("Only text content is supported; images, audio and files are not.")
            else:
                raise UnsupportedMessageError("Unsupported content part in message.")
        return "\n".join(chunks)
    raise UnsupportedMessageError("Message content must be a string or a list of text parts.")


def build_prompt(messages: list[tuple[str, str]]) -> str:
    """Join (role, text) pairs into one prompt.

    A lone user message is sent verbatim. Anything else is written as a labelled
    transcript so the model sees the system rules and earlier turns.
    """
    if not messages:
        raise UnsupportedMessageError("messages must not be empty.")
    if len(messages) == 1 and messages[0][0] == "user":
        return messages[0][1].strip()
    blocks = []
    for role, text in messages:
        label = ROLE_LABELS.get(role)
        if label is None:
            raise UnsupportedMessageError(f"Unsupported message role: {role!r}.")
        blocks.append(f"{label}:\n{text.strip()}")
    return "\n\n".join(blocks)
