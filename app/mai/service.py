"""Sign-in through the university account. The state cookie itself is set and read by the web layer."""

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from redis.asyncio import Redis

from app.auth.rate_limit import IpLimiter
from app.auth.schemas import TokenPair
from app.auth.service import AuthService
from app.core.exceptions import BadRequest, NotFound
from app.core.redis import REDIS_ERRORS
from app.mai.provider import DemoMaiProvider, MaiProvider, MaiUnavailable
from app.repositories.external_identity import ExternalIdentityRepository
from app.users.external import ExternalProfile

log = logging.getLogger(__name__)


class InvalidMaiState(BadRequest):
    default_message = "Sign-in session does not match, start again"


class InvalidMaiCode(BadRequest):
    default_message = "Sign-in code is invalid or expired, start again"


class InvalidMaiTicket(BadRequest):
    default_message = "Registration link is invalid or expired, sign in again"


@dataclass(frozen=True)
class MaiSignIn:
    """Exactly one field is set: tokens of a known athlete, or a registration ticket for a newcomer."""

    tokens: TokenPair | None = None
    ticket: str | None = None


class RegistrationTickets:
    """The profile stays on the server: the browser only gets a random reference to it."""

    PREFIX = "mai:ticket:"
    TTL_S = 900

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def issue(self, profile: ExternalProfile) -> str:
        ticket = secrets.token_urlsafe(32)
        try:
            await self.redis.set(self.PREFIX + ticket, profile.model_dump_json(), ex=self.TTL_S)
        except REDIS_ERRORS:
            raise self._closed() from None
        return ticket

    async def read(self, ticket: str) -> ExternalProfile | None:
        try:
            raw = await self.redis.get(self.PREFIX + ticket)
        except REDIS_ERRORS:
            raise self._closed() from None
        return ExternalProfile.model_validate_json(raw) if raw else None

    async def take(self, ticket: str) -> tuple[str, int] | None:
        """Atomically remove the ticket, returning its content and remaining lifetime in ms."""
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.pttl(self.PREFIX + ticket)
                pipe.getdel(self.PREFIX + ticket)
                ttl_ms, raw = await pipe.execute()
        except REDIS_ERRORS:
            raise self._closed() from None
        return (raw, ttl_ms) if raw else None

    async def put_back(self, ticket: str, raw: str, ttl_ms: int) -> None:
        if ttl_ms <= 0:
            return
        try:
            await self.redis.set(self.PREFIX + ticket, raw, px=ttl_ms, nx=True)
        except REDIS_ERRORS:
            log.warning("Redis unavailable: registration ticket not restored")

    @staticmethod
    def _closed() -> MaiUnavailable:
        log.warning("Redis unavailable: university sign-in is closed")
        return MaiUnavailable()


class MaiService:
    def __init__(
        self,
        provider: MaiProvider,
        tickets: RegistrationTickets,
        identities: ExternalIdentityRepository,
        auth: AuthService,
        demo_limiter: IpLimiter,
        *,
        enabled: bool,
    ) -> None:
        self.provider = provider
        self.tickets = tickets
        self.identities = identities
        self.auth = auth
        self.demo_limiter = demo_limiter
        self.enabled = enabled

    def start(self) -> tuple[str, str]:
        """(state for the HttpOnly cookie, address to redirect to)."""
        self._require_enabled()
        state = secrets.token_urlsafe(32)
        return state, self.provider.authorize_url(state)

    def demo_students(self) -> tuple[ExternalProfile, ...]:
        return self._demo().students()

    async def issue_demo_code(self, subject: str, ip: str | None) -> str:
        demo = self._demo()
        await self.demo_limiter.check(ip)
        code = await demo.issue_code(subject)
        if code is None:
            raise NotFound
        return code

    async def callback(
        self,
        code: str | None,
        state: str | None,
        cookie_state: str | None,
        *,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> MaiSignIn:
        self._require_enabled()
        if not state or not cookie_state or not secrets.compare_digest(state.encode(), cookie_state.encode()):
            raise InvalidMaiState
        profile = await self.provider.exchange(code) if code else None
        if profile is None:
            raise InvalidMaiCode
        user = await self.identities.get_by_mai_subject(profile.subject)
        if user is None:
            return MaiSignIn(ticket=await self.tickets.issue(profile))
        return MaiSignIn(tokens=await self.auth.login_external(user, user_agent, ip))

    async def read_ticket(self, ticket: str) -> ExternalProfile | None:
        self._require_enabled()
        return await self.tickets.read(ticket)

    @asynccontextmanager
    async def consume_ticket(self, ticket: str) -> AsyncIterator[ExternalProfile]:
        """Wrap the registration: one caller owns the ticket, and it comes back only if the block raises."""
        self._require_enabled()
        taken = await self.tickets.take(ticket)
        if taken is None:
            raise InvalidMaiTicket
        raw, ttl_ms = taken
        try:
            yield ExternalProfile.model_validate_json(raw)
        except BaseException:
            await self.tickets.put_back(ticket, raw, ttl_ms)
            raise

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise NotFound

    def _demo(self) -> DemoMaiProvider:
        self._require_enabled()
        if not isinstance(self.provider, DemoMaiProvider):
            raise NotFound
        return self.provider
