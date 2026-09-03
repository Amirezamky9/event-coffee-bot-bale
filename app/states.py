"""aiogram FSM StatesGroups for the multi-step flows.

One group per independent flow keeps state sets small and readable.
"""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class Checkout(StatesGroup):
    first_name = State()
    last_name = State()
    phone = State()
    postal_code = State()
    address = State()
    # after all fields: awaiting either confirm or edit-choice
    review = State()
    # when editing, remember which field to re-ask
    editing = State()


class Payment(StatesGroup):
    awaiting_receipt = State()  # waiting for a photo


class RejectReason(StatesGroup):
    awaiting_reason = State()  # admin writes reject reason


class TrackingNote(StatesGroup):
    awaiting_note = State()  # admin writes a delivery/status note


class ProductAdd(StatesGroup):
    name = State()
    stock = State()
    price = State()
    weights = State()
    markups = State()
    admin_held = State()
    image = State()  # photo or /skip


class ProductEdit(StatesGroup):
    # which field + which product live in state data (edit_product_id,
    # edit_field); only the new value is typed in this state.
    value = State()


class CustomerSearch(StatesGroup):
    awaiting_query = State()


class BroadcastState(StatesGroup):
    waiting_for_message = State()
    confirming = State()


ALL_STATES = [
    Checkout,
    Payment,
    RejectReason,
    TrackingNote,
    ProductAdd,
    ProductEdit,
    CustomerSearch,
    BroadcastState,
]
