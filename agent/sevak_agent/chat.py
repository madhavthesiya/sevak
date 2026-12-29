"""One message from the customer, from limits to the saved reply."""

import logging
from dataclasses import dataclass
from uuid import UUID

from sevak_agent import loop, prompt
from sevak_agent.actions import Actions, view
from sevak_agent.config import Settings
from sevak_agent.model import Model, ModelBusy
from sevak_agent.proposals import PROPOSAL_TOOLS
from sevak_agent.sevak import CustomerApi, SevakApi
from sevak_agent.store import AlreadyAnswering, Conversation, Store
from sevak_agent.tools import READ_TOOLS, Tool, Toolbox, Turn, open_bookings, short_address

log = logging.getLogger("sevak_agent")

MAX_CUSTOMER_MESSAGES = 30
MAX_INPUT_TOKENS = 7500

HANDED_OVER = (
    "I've recorded your request for the SEVAK team, with the details of this chat. "
    "SEVAK is a demo project, so nobody is on duty to reply. "
    "You can still manage your bookings yourself on the My bookings page."
)


@dataclass(frozen=True)
class Setup:
    """What the model is given. The evals swap it to compare versions."""

    tools: list[Tool]
    rules: str
    version: str


DEFAULT = Setup([*READ_TOOLS, *PROPOSAL_TOOLS], prompt.RULES, prompt.VERSION)


class ChatProblem(Exception):
    """Shown to the customer as it is."""

    def __init__(self, status: int, kind: str, detail: str):
        super().__init__(kind)
        self.status = status
        self.kind = kind
        self.detail = detail


class QuotaUsed(Exception):
    pass


def not_found() -> ChatProblem:
    return ChatProblem(404, "not-found", "This chat doesn't exist any more. Please start a new one.")


class ChatService:
    def __init__(self, settings: Settings, store: Store, sevak: SevakApi, model: Model, setup: Setup = DEFAULT):
        self._settings = settings
        self._store = store
        self._sevak = sevak
        self._model = model
        self._setup = setup
        self._toolbox = Toolbox(setup.tools)
        self._actions = Actions(store)

    def customer(self, token: str) -> tuple[CustomerApi, dict]:
        """Asks the API who this token belongs to, so the agent never needs the key that signs tokens."""
        api = self._sevak.as_customer(token)
        me = api.me()
        if me["role"] != "customer":
            raise ChatProblem(403, "customers-only", "The support chat is for customers.")
        return api, me

    def read(self, token: str, conversation_id: UUID) -> dict:
        api, me = self.customer(token)
        self._actions.settle(api, me["userId"], conversation_id)
        return self._view(self._load(me["userId"], conversation_id))

    def confirm(self, token: str, action_id: UUID) -> dict:
        api, me = self.customer(token)
        return self._after(me["userId"], self._actions.confirm(api, me["userId"], action_id))

    def dismiss(self, token: str, action_id: UUID) -> dict:
        _, me = self.customer(token)
        return self._after(me["userId"], self._actions.dismiss(me["userId"], action_id))

    def _after(self, user_id: int, conversation_id: UUID | None) -> dict:
        if conversation_id is None:
            raise not_found()
        return self._view(self._load(user_id, conversation_id))

    def send(self, token: str, conversation_id: UUID | None, text: str) -> dict:
        api, me = self.customer(token)
        user_id = me["userId"]
        if self._store.messages_in_the_last_hour(user_id) >= self._settings.messages_per_hour:
            raise ChatProblem(
                429,
                "too-many-messages",
                "You've reached this hour's limit for the chat. Please try again later.",
            )
        if conversation_id is None:
            addresses = [short_address(row) for row in api.addresses()]
            context = prompt.context(me["fullName"], open_bookings(api), addresses)
            conversation_id = self._store.start(user_id, self._model.name, self._setup.version, context)
        else:
            self._actions.settle(api, user_id, conversation_id)  # So the model knows how they ended.
        conversation = self._load(user_id, conversation_id)
        self._refuse_if_over(user_id, conversation)

        question = {"role": "user", "content": text}
        turn = Turn(api=api)
        steps: list[loop.Step] = []
        try:
            outcome = loop.run(
                self._model,
                self._toolbox,
                turn,
                [{"role": "system", "content": self._setup.rules}, *conversation.messages, question],
                steps.append,
                self._count_request,
            )
        except QuotaUsed as error:
            raise ChatProblem(
                503,
                "quota-used",
                "The assistant has answered all it can today. You can still use My bookings for everything.",
            ) from error
        except ModelBusy as error:
            log.warning("AI service unavailable in chat %s: %s", conversation_id, error)
            raise ChatProblem(
                503, "assistant-busy", "The assistant is busy right now. Please send that again in a minute."
            ) from error
        finally:
            if steps:
                self._store.log_steps(user_id, conversation_id, self._model.name, steps)

        added = [question, *outcome.messages]
        if turn.handover_reason:
            added.append({"role": "assistant", "content": HANDED_OVER})
        try:
            self._store.save_turn(
                user_id, conversation, added, list(turn.proposals.values()), turn.handover_reason
            )
        except AlreadyAnswering as error:
            raise ChatProblem(
                409, "already-answering", "I'm still answering your last message. Please wait a moment."
            ) from error
        return self._view(self._load(user_id, conversation_id))

    def _load(self, user_id: int, conversation_id: UUID) -> Conversation:
        conversation = self._store.load(user_id, conversation_id)
        if conversation is None:
            raise not_found()
        return conversation

    def _refuse_if_over(self, user_id: int, conversation: Conversation) -> None:
        if conversation.handed_over_at:
            raise ChatProblem(409, "chat-over", "This chat was handed over. Please start a new one.")
        tokens = self._store.last_input_tokens(user_id, conversation.conversation_id)
        if conversation.customer_messages >= MAX_CUSTOMER_MESSAGES or tokens > MAX_INPUT_TOKENS:
            raise ChatProblem(409, "chat-over", "This chat has become too long. Please start a new one.")

    def _count_request(self) -> None:
        if not self._store.take_request(self._model.name, self._settings.daily_requests):
            raise QuotaUsed

    @staticmethod
    def _view(conversation: Conversation) -> dict:
        """What the customer may see: what they wrote, what the assistant answered, and the cards."""
        who = {"user": "customer", "assistant": "assistant"}
        return {
            "conversationId": str(conversation.conversation_id),
            "messages": [
                {
                    "from": who[message["role"]],
                    "text": message["content"],
                    "actions": [view(a) for a in conversation.actions if a.position == position],
                }
                for position, message in enumerate(conversation.messages)
                if message["role"] in who and message.get("content") and not message.get("tool_calls")
            ],
            "handedOver": conversation.handed_over_at is not None,
        }
