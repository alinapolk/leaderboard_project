OPEN_GUARDS = []
ORDER_CONTROLS = []


def register_open_guard(callback):
    if callback not in OPEN_GUARDS:
        OPEN_GUARDS.append(callback)


def register_order_control(callback):
    if callback not in ORDER_CONTROLS:
        ORDER_CONTROLS.append(callback)


def open_guard_reasons(event):
    reasons = []
    for callback in OPEN_GUARDS:
        reasons.extend(callback(event) or [])
    return reasons


def order_controlled(event):
    return any(callback(event) for callback in ORDER_CONTROLS)
