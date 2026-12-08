from datetime import datetime, timedelta, timezone
import logging
from typing import Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models.payment import Payment, PaymentEvent
from app.db.models.plan import Plan
from app.db.models.subscription import Subscription
from app.db.models.user import User
from app.db.models.vpn_node import VPNNode
from app.db.models.vpn_client import VPNClient
from app.db.models.referral_reward import ReferralReward
from app.schemas.payment import PaymentCreate
from app.services.provisioning import (
    ProvisioningConflict,
    ProvisioningError,
    ProvisioningInvalid,
    ProvisioningNotFound,
    ProvisioningResult,
    ProvisioningThreeXUIError,
    commit_provisioning,
    provision_subscription,
    renew_paid_subscription,
)
from app.services.threexui import ThreeXUIClient
from app.services.telegram_proxy_subscriptions import TELEGRAM_PROXY_PRODUCT, proxy_gateway, update_proxy_access
from app.services.payment_providers import get_payment_provider
from app.services.vpn_expiration import revoke_vpn_client


logger = logging.getLogger(__name__)


class PaymentError(Exception):
    pass


class PaymentNotFound(PaymentError):
    pass


class PaymentInvalidTransition(PaymentError):
    pass


class PaymentProvisioningError(PaymentError):
    pass


STATUS_ALIASES = {
    "succeeded": "paid",
    "success": "paid",
    "canceled": "cancelled",
}

ALLOWED_TRANSITIONS = {
    "pending": {"processing", "paid", "failed", "cancelled", "expired"},
    "processing": {"paid", "failed", "cancelled", "expired"},
    "paid": {"refunded"},
    "failed": set(),
    "cancelled": set(),
    "expired": set(),
    "refunded": set(),
}


def _merge_payment_details(current: dict | None, incoming: dict | None) -> dict:
    merged = dict(current or {})
    incoming = dict(incoming or {})
    incoming_source = incoming.pop("source", None)
    if incoming_source:
        if "source" not in merged:
            merged["source"] = incoming_source
        elif merged["source"] != incoming_source:
            merged["last_event_source"] = incoming_source
    if "platega" in incoming and isinstance(incoming["platega"], dict):
        existing_platega = merged.get("platega") if isinstance(merged.get("platega"), dict) else {}
        merged["platega"] = {**existing_platega, **incoming.pop("platega")}
    merged.update(incoming)
    return merged


async def _payment_for_duplicate_event(
    db: AsyncSession,
    *,
    provider: str,
    event_id: str,
) -> Payment | None:
    result = await db.execute(
        select(PaymentEvent).where(
            PaymentEvent.provider == provider,
            PaymentEvent.event_id == event_id,
        )
    )
    event = result.scalar_one_or_none()
    if event is None:
        return None
    return await db.get(Payment, event.payment_id)


async def checkout_node(db: AsyncSession, plan: Plan, node_id: int) -> VPNNode:
    if plan.product == TELEGRAM_PROXY_PRODUCT:
        try:
            node, _ = await proxy_gateway(db)
        except ProvisioningInvalid as exc:
            raise PaymentInvalidTransition(str(exc)) from exc
        return node
    node = await db.get(VPNNode, node_id)
    if node is None:
        raise PaymentNotFound("VPN node not found")
    if node.status != "active":
        raise PaymentInvalidTransition("VPN node is not active")
    return node


async def create_payment(
    db: AsyncSession,
    data: PaymentCreate,
    *,
    provider: str,
) -> Payment:
    existing_result = await db.execute(
        select(Payment).where(Payment.idempotency_key == data.idempotency_key)
    )
    existing = existing_result.scalar_one_or_none()
    if existing is not None:
        return existing

    user = await db.get(User, data.user_id)
    plan = await db.get(Plan, data.plan_id)
    if user is None:
        raise PaymentNotFound("User not found")
    if plan is None or not plan.is_active:
        raise PaymentNotFound("Plan not found")
    node = await checkout_node(db, plan, data.node_id)

    adapter = get_payment_provider(provider)
    provider_payment = await adapter.create(idempotency_key=data.idempotency_key)
    payment = Payment(
        user_id=data.user_id,
        plan_id=data.plan_id,
        node_id=node.id,
        provider=provider,
        provider_payment_id=provider_payment.provider_payment_id,
        idempotency_key=data.idempotency_key,
        amount=plan.price,
        currency=plan.currency,
        status=provider_payment.status,
        client_type=data.client_type,
        flow=data.flow,
        fingerprint=data.fingerprint,
        details={
            **(provider_payment.details or {}),
            **({"proxy_duration_days": plan.duration_days} if plan.product == TELEGRAM_PROXY_PRODUCT else {}),
        },
    )
    db.add(payment)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        result = await db.execute(
            select(Payment).where(Payment.idempotency_key == data.idempotency_key)
        )
        payment = result.scalar_one()
    else:
        await db.refresh(payment)
    return payment


async def process_payment_event(
    db: AsyncSession,
    *,
    provider: str,
    event_id: str,
    provider_payment_id: str,
    target_status: str,
    payload: dict,
    occurred_at: datetime | None = None,
    panel_factory: Callable[..., ThreeXUIClient] = ThreeXUIClient,
) -> Payment:
    target_status = STATUS_ALIASES.get(target_status.lower(), target_status.lower())
    if target_status not in ALLOWED_TRANSITIONS:
        raise PaymentInvalidTransition(f"Unsupported payment status: {target_status}")

    duplicate_result = await db.execute(
        select(PaymentEvent).where(
            PaymentEvent.provider == provider,
            PaymentEvent.event_id == event_id,
        )
    )
    duplicate = duplicate_result.scalar_one_or_none()
    if duplicate is not None:
        payment = await db.get(Payment, duplicate.payment_id)
        if payment is None:
            raise PaymentNotFound("Payment not found")
        return payment

    payment_result = await db.execute(
        select(Payment)
        .where(
            Payment.provider == provider,
            Payment.provider_payment_id == provider_payment_id,
        )
        .with_for_update()
    )
    payment = payment_result.scalar_one_or_none()
    if payment is None:
        raise PaymentNotFound("Payment not found")

    event = PaymentEvent(
        payment_id=payment.id,
        provider=provider,
        event_id=event_id,
        event_type=target_status,
        status="processed",
        payload=payload,
        processed_at=datetime.now(timezone.utc),
    )
    db.add(event)

    if target_status == payment.status:
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            payment = await _payment_for_duplicate_event(
                db,
                provider=provider,
                event_id=event_id,
            )
            if payment is None:
                raise
        await db.refresh(payment)
        return payment

    if target_status not in ALLOWED_TRANSITIONS.get(payment.status, set()):
        current_status = payment.status
        await db.rollback()
        raise PaymentInvalidTransition(
            f"Payment transition {current_status} -> {target_status} is not allowed"
        )

    now = occurred_at or datetime.now(timezone.utc)
    provisioning: ProvisioningResult | None = None
    proxy_change = None
    needs_access = target_status == "paid" and payment.subscription_id is None and payment.telegram_proxy_subscription_id is None
    proxy_refund = target_status == "refunded" and payment.telegram_proxy_subscription_id is not None
    plan = await db.get(Plan, payment.plan_id) if needs_access or proxy_refund else None
    if (needs_access and plan is not None and plan.product == TELEGRAM_PROXY_PRODUCT) or proxy_refund:
        try:
            if plan is None:
                raise ProvisioningNotFound("Plan not found")
            proxy_change = await update_proxy_access(
                db, payment, plan, now, refund=proxy_refund, panel_factory=panel_factory
            )
        except ProvisioningNotFound as exc:
            await db.rollback()
            raise PaymentNotFound(str(exc)) from exc
        except ProvisioningInvalid as exc:
            await db.rollback()
            raise PaymentInvalidTransition(str(exc)) from exc
        except ProvisioningError as exc:
            await db.rollback()
            raise PaymentProvisioningError(str(exc)) from exc
        payment.telegram_proxy_subscription_id = proxy_change.subscription.id
    elif needs_access:
        if payment.node_id is None:
            await db.rollback()
            raise PaymentInvalidTransition("Payment has no VPN node")
        try:
            renewable = (
                await db.execute(
                    select(Subscription)
                    .where(
                        Subscription.user_id == payment.user_id,
                        Subscription.status.in_(("active", "expired")),
                    )
                    .order_by(
                        (Subscription.status == "active").desc(),
                        Subscription.expires_at.desc(),
                        Subscription.id.desc(),
                    )
                    .with_for_update()
                )
            ).scalars().first()
            if renewable is not None:
                if plan is None:
                    raise ProvisioningNotFound("Plan not found")
                provisioning = await renew_paid_subscription(
                    db,
                    subscription=renewable,
                    plan=plan,
                    node_id=payment.node_id,
                    client_type=payment.client_type,
                    flow=payment.flow,
                    fingerprint=payment.fingerprint,
                    panel_factory=panel_factory,
                )
            else:
                provisioning = await provision_subscription(
                    db,
                    user_id=payment.user_id,
                    plan_id=payment.plan_id,
                    node_id=payment.node_id,
                    client_type=payment.client_type,
                    flow=payment.flow,
                    fingerprint=payment.fingerprint,
                    panel_factory=panel_factory,
                )
        except ProvisioningNotFound as exc:
            await db.rollback()
            raise PaymentNotFound(str(exc)) from exc
        except (ProvisioningConflict, ProvisioningInvalid) as exc:
            await db.rollback()
            raise PaymentInvalidTransition(str(exc)) from exc
        except ProvisioningThreeXUIError as exc:
            await db.rollback()
            raise PaymentProvisioningError(str(exc)) from exc
        except ProvisioningError as exc:
            await db.rollback()
            raise PaymentProvisioningError(str(exc)) from exc
        payment.subscription_id = provisioning.subscription.id
        logger.info(
            "payment_subscription_provisioned",
            extra={
                "event_type": "payment_subscription_provisioned",
                "payment_id": payment.id,
                "provider": payment.provider,
                "subscription_id": provisioning.subscription.id,
                "client_id": provisioning.client.id,
                "user_id": payment.user_id,
            },
        )

    if target_status == "refunded" and payment.subscription_id is not None:
        subscription = await db.get(Subscription, payment.subscription_id)
        if subscription is not None and subscription.status == "active":
            client_result = await db.execute(
                select(VPNClient).where(
                    VPNClient.subscription_id == subscription.id,
                    VPNClient.status == "active",
                )
            )
            clients = client_result.scalars().all()
            for client in clients:
                revoked = await revoke_vpn_client(
                    db,
                    client,
                    now,
                    panel_factory=panel_factory,
                )
                if not revoked:
                    await db.rollback()
                    raise PaymentProvisioningError(
                        f"Could not revoke VPN client {client.id} for refund"
                    )
            subscription.status = "cancelled"

    payment.status = target_status
    proxy_duration = (payment.details or {}).get("proxy_duration_days")
    payment.details = _merge_payment_details(payment.details, payload.get("details", {}))
    if proxy_duration is not None:
        payment.details = {**payment.details, "proxy_duration_days": proxy_duration}
    if target_status == "paid":
        payment.paid_at = now
    elif target_status == "failed":
        payment.failed_at = now
    elif target_status == "cancelled":
        payment.cancelled_at = now
    elif target_status == "refunded":
        payment.refunded_at = now

    try:
        if provisioning is not None or proxy_change is not None:
            await commit_provisioning(db, provisioning or proxy_change)
        else:
            await db.commit()
    except IntegrityError:
        await db.rollback()
        payment = await _payment_for_duplicate_event(
            db,
            provider=provider,
            event_id=event_id,
        )
        if payment is None:
            raise
    await db.refresh(payment)
    if target_status == "paid" and payment.subscription_id is not None:
        await apply_referral_reward(db, payment)
    return payment


async def apply_referral_reward(db: AsyncSession, payment: Payment) -> None:
    invitee = await db.get(User, payment.user_id)
    if invitee is None or invitee.referred_by_user_id is None:
        return
    existing = await db.scalar(select(ReferralReward).where(ReferralReward.invitee_id == invitee.id))
    if existing is not None:
        return
    inviter = await db.get(User, invitee.referred_by_user_id)
    if inviter is None:
        return
    subscription = await db.scalar(
        select(Subscription).where(
            Subscription.user_id == inviter.id,
            Subscription.status == "active",
        ).with_for_update()
    )
    if subscription is None:
        return
    subscription.expires_at = subscription.expires_at + timedelta(days=7)
    db.add(ReferralReward(inviter_id=inviter.id, invitee_id=invitee.id, payment_id=payment.id, rewarded_days=7))
    await db.commit()
    logger.info("referral_reward_applied", extra={"event_type": "referral_reward_applied", "inviter_id": inviter.id, "invitee_id": invitee.id, "payment_id": payment.id})
