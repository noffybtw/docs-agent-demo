"""FSM states of one chat (aiogram StatesGroup). No state = waiting for a new request."""

from aiogram.fsm.state import State, StatesGroup


class ContractFlow(StatesGroup):
    collecting = State()  # the bot asked for missing or rejected fields; FSM data holds the draft
