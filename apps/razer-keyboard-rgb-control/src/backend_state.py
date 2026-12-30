"""Backend-state helpers."""


def did_keyboard_become_available(previous_state=None, next_state=None):
    previous_keyboard = (previous_state or {}).get("keyboard")
    next_keyboard = (next_state or {}).get("keyboard")
    return bool(next_keyboard) and (
        not previous_keyboard
        or previous_keyboard.get("serial") != next_keyboard.get("serial")
    )
