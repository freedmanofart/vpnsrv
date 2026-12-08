import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Payment, Plan, TelegramProxySubscription, User, VPNNode, VPNNodeConfig
from app.services.provisioning import ProvisioningInvalid, ProvisioningNotFound, ProvisioningThreeXUIError
from app.services.telegram_proxy import TelegramProxy, configured_telegram_proxy
from app.services.threexui import ThreeXUIClient, ThreeXUIClientNotFound, ThreeXUIError


TELEGRAM_PROXY_PRODUCT = "telegram_proxy"
logger = logging.getLogger(__name__)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _proxy_domain() -> str:
    proxy = configured_telegram_proxy()
    try:
        raw = bytes.fromhex(proxy.secret) if proxy else b""
        if len(raw) > 17 and raw[0] == 0xEE:
            raw[17:].decode("ascii")
            return raw[17:].hex()
    except (ValueError, UnicodeError):
        pass
    raise ProvisioningInvalid("Telegram Proxy не готов к продаже")


async def proxy_gateway(db: AsyncSession) -> tuple[VPNNode, VPNNodeConfig]:
    proxy = configured_telegram_proxy()
    _proxy_domain()
    rows = (await db.execute(
        select(VPNNode, VPNNodeConfig).join(VPNNodeConfig)
        .where(VPNNode.status == "active", VPNNodeConfig.protocol == "vless")
    )).all()
    for node, cfg in rows:
        inbound = cfg.config.get("telegram_proxy_inbound_id")
        if type(inbound) is int and inbound > 0 and cfg.config.get("api_address"):
            if cfg.config.get("share_address", node.ip_address) == proxy.server:
                return node, cfg
    raise ProvisioningInvalid("Telegram Proxy не готов к продаже")


async def active_proxy_subscriptions(
    db: AsyncSession, user_id: int
) -> list[TelegramProxySubscription]:
    return list(await db.scalars(
        select(TelegramProxySubscription).where(
            TelegramProxySubscription.user_id == user_id,
            TelegramProxySubscription.expires_at > datetime.now(timezone.utc),
        ).order_by(TelegramProxySubscription.expires_at.desc(), TelegramProxySubscription.id.desc())
    ))


def subscription_proxy(subscription: TelegramProxySubscription) -> TelegramProxy | None:
    proxy = configured_telegram_proxy()
    if proxy is None or _utc(subscription.expires_at) <= datetime.now(timezone.utc):
        return None
    return TelegramProxy(proxy.server, proxy.port, subscription.secret)


@dataclass
class ProxyChange:
    subscription: TelegramProxySubscription
    panel: ThreeXUIClient
    inbound_id: int
    email: str
    secret: str
    previous_expiry: datetime | None

    async def apply(self, expiry: datetime, now: datetime) -> None:
        await self.panel.put_mtproto_user(
            self.inbound_id, self.email, self.secret, int(expiry.timestamp() * 1000),
            enabled=expiry > now,
        )

    async def compensate(self) -> None:
        try:
            if self.previous_expiry is None:
                await self.panel.remove_client(self.email)
            else:
                await self.apply(self.previous_expiry, datetime.now(timezone.utc))
        except ThreeXUIClientNotFound:
            pass
        except ThreeXUIError:
            logger.warning("Failed to restore Telegram Proxy panel state", extra={"client": self.email})


async def update_proxy_access(
    db: AsyncSession,
    payment: Payment,
    plan: Plan,
    now: datetime,
    *,
    refund: bool,
    panel_factory: Callable[..., ThreeXUIClient],
) -> ProxyChange:
    now = _utc(now)
    if await db.scalar(select(User.id).where(User.id == payment.user_id).with_for_update()) is None:
        raise ProvisioningNotFound("User not found")
    if refund:
        sub = await db.get(TelegramProxySubscription, payment.telegram_proxy_subscription_id, with_for_update=True)
        if sub is None or sub.user_id != payment.user_id:
            raise ProvisioningNotFound("Telegram Proxy subscription not found")
        remaining = (await db.execute(
            select(Payment.paid_at, Payment.details, Plan.duration_days)
            .join(Plan, Payment.plan_id == Plan.id)
            .where(
                Payment.telegram_proxy_subscription_id == sub.id,
                Payment.id != payment.id,
                Payment.status == "paid",
                Payment.paid_at.is_not(None),
            ).order_by(Payment.paid_at, Payment.id)
        )).all()
        expiry = None
        for paid_at, details, days in remaining:
            paid_at = _utc(paid_at)
            expiry = max(expiry or paid_at, paid_at) + timedelta(days=(details or {}).get("proxy_duration_days", days))
        expiry = expiry or now
    else:
        sub = await db.scalar(
            select(TelegramProxySubscription).where(TelegramProxySubscription.user_id == payment.user_id)
            .order_by(TelegramProxySubscription.expires_at.desc(), TelegramProxySubscription.id.desc())
            .limit(1).with_for_update()
        )
        duration = (payment.details or {}).get("proxy_duration_days", plan.duration_days)
        expiry = max(_utc(sub.expires_at), now) + timedelta(days=duration) if sub else now + timedelta(days=duration)
    previous_expiry = _utc(sub.expires_at) if sub else None
    if sub is None:
        node, cfg = await proxy_gateway(db)
        sub = TelegramProxySubscription(
            user_id=payment.user_id,
            plan_id=plan.id,
            node_id=node.id,
            inbound_id=cfg.config["telegram_proxy_inbound_id"],
            panel_email=f"telegram-proxy-{payment.id}",
            secret="ee" + secrets.token_hex(16) + _proxy_domain(),
            starts_at=now,
            expires_at=expiry,
        )
        db.add(sub)
        await db.flush()
    else:
        cfg = await db.scalar(select(VPNNodeConfig).where(
            VPNNodeConfig.node_id == sub.node_id, VPNNodeConfig.protocol == "vless"
        ))
        if cfg is None or not cfg.config.get("api_address"):
            raise ProvisioningInvalid("Telegram Proxy временно недоступен")
        if not refund:
            sub.plan_id = plan.id
            if previous_expiry <= now:
                sub.starts_at = now
        sub.expires_at = expiry
    change = ProxyChange(
        subscription=sub,
        panel=panel_factory(address=cfg.config["api_address"]),
        inbound_id=sub.inbound_id,
        email=sub.panel_email,
        secret=sub.secret,
        previous_expiry=previous_expiry,
    )
    try:
        await change.apply(expiry, now)
    except ThreeXUIError as exc:
        await change.compensate()
        raise ProvisioningThreeXUIError("Не удалось обновить ключ Telegram Proxy") from exc
    return change
