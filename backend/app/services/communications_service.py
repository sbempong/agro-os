"""
Communications Service

Wraps Moolre SMS sending with AgroOS-specific templates and
persists all outbound messages to CommunicationLog.
"""

import logging
import uuid
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models.models import (
    CommunicationLog,
    Loan,
    LoanReminder,
    MessageType,
    SettlementLine,
    SettlementRun,
)
from app.models.models import (
    CooperativeMembership as Farmer,
)
from app.services import entitlements
from app.services.providers.base import SmsProvider

logger = logging.getLogger(__name__)


def _default_sms_provider():
    from app.services.providers.factory import get_sms_provider
    return get_sms_provider()


NO_CONSENT_STATUS = "skipped_no_consent"
NO_QUOTA_STATUS = "skipped_no_quota"
NO_CONSENT_MESSAGE = "Member has not consented to SMS; message not sent."


def has_sms_consent(membership) -> bool:
    """True when a membership may receive SMS (#247). Missing object → False."""
    return bool(membership is not None and getattr(membership, "sms_consent", False))


class CommunicationsService:
    """Send SMS messages and log all communication.

    Every member-addressed send path checks ``sms_consent`` on the membership
    *before* calling the provider (#247). Opted-out members produce a
    ``skipped_no_consent`` CommunicationLog row with zero recipients so the
    decision is auditable, and the method returns ``{"success": False,
    "skipped": True}``.

    Messages a cooperative chooses to send (broadcasts, dues reminders,
    announcements, task notices) come out of its monthly quota through
    :meth:`_send_within_quota`. Messages about a payment or a loan never do, and
    are never blocked by it.
    """

    def __init__(self, sms_provider: SmsProvider | None = None) -> None:
        self.sms = sms_provider or _default_sms_provider()

    def _skip_no_consent(
        self,
        *,
        db: Session,
        cooperative_id: int | None,
        body: str,
        sent_by: str | None = None,
        provider_ref: str | None = None,
    ) -> dict:
        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=cooperative_id,
            recipients_count=0,
            body=body,
            provider_ref=provider_ref,
            sent_by=sent_by,
            status=NO_CONSENT_STATUS,
        )
        return {"success": False, "skipped": True, "message": NO_CONSENT_MESSAGE, "log_id": log.id}

    async def _send_within_quota(
        self, db: Session, cooperative_id: int, recipients: int, send
    ) -> dict:
        """Run ``send()`` once the messages are taken from the monthly quota.

        Raises ``EntitlementError`` before sending when the quota is too small.
        Messages are given back only when the provider definitely refused them.
        """
        entitlements.reserve_sms(db, cooperative_id, recipients)
        result = await send()
        if not result["success"] and not result.get("outcome_unknown"):
            entitlements.release_sms(db, cooperative_id, recipients)
        return result

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    async def send_dues_reminder(
        self,
        farmer: Farmer,
        amount: float,
        due_date: str,
        db: Session,
        sent_by: str | None = None,
    ) -> dict:
        """Send a dues reminder with the configured AgroOS menu code."""
        from app.config import get_settings

        settings = get_settings()
        ussd_code = settings.agroos_ussd_code.strip() or "*919*4020#"

        message = (
            f"Dear {farmer.name}, your cooperative dues of GHS {amount:.2f} are due by {due_date}. "
            f"Dial {ussd_code} and choose Pay Dues. - AgroOS"
        )
        if not has_sms_consent(farmer):
            return self._skip_no_consent(db=db, cooperative_id=farmer.cooperative_id, body=message, sent_by=sent_by)

        result = await self._send_within_quota(
            db,
            farmer.cooperative_id,
            1,
            lambda: self.sms.send_sms(recipient=farmer.phone, message=message),
        )

        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=farmer.cooperative_id,
            recipients_count=1,
            body=message,
            provider_ref=result.get("raw", {}).get("data"),
            sent_by=sent_by,
            status="sent" if result["success"] else "failed",
        )

        return {
            "success": result["success"],
            "message": result["message"],
            "log_id": log.id,
        }

    async def send_payment_confirmation(
        self,
        farmer: Farmer,
        amount: float,
        reference: str,
        db: Session,
    ) -> dict:
        """Send an SMS confirmation after a successful payment webhook."""
        message = (
            f"AgroOS: Payment of GHS {amount:.2f} received. Ref: {reference}. "
            f"Your Trust Score has been updated. Thank you!"
        )
        if not has_sms_consent(farmer):
            return self._skip_no_consent(db=db, cooperative_id=farmer.cooperative_id, body=message, provider_ref=reference)
        result = await self.sms.send_sms(
            recipient=farmer.phone,
            message=message,
        )
        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=farmer.cooperative_id,
            recipients_count=1,
            body=message,
            provider_ref=reference,
            status="sent" if result["success"] else "failed",
        )
        return {"success": result["success"], "log_id": log.id}

    async def send_loan_rejection(
        self,
        *,
        loan: Loan,
        farmer: Farmer,
        reason: str,
        db: Session,
        sent_by: str | None = None,
    ) -> dict:
        """Tell a farmer why a loan request was rejected."""
        message = (
            f"AgroOS: Your loan request #{loan.id} for GHS {loan.amount:.2f} "
            f"was not approved. Reason: {reason}"
        )
        if not has_sms_consent(farmer):
            return self._skip_no_consent(db=db, cooperative_id=farmer.cooperative_id, body=message[:160], sent_by=sent_by)
        result = await self.sms.send_sms(
            recipient=farmer.phone,
            message=message[:160],
        )
        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=farmer.cooperative_id,
            recipients_count=1,
            body=message[:160],
            provider_ref=result.get("raw", {}).get("data"),
            sent_by=sent_by,
            status="sent" if result["success"] else "failed",
        )
        return {
            "success": result["success"],
            "message": result.get("message", ""),
            "log_id": log.id,
        }

    async def send_loan_repayment_reminder(
        self,
        *,
        loan: Loan,
        farmer: Farmer,
        reminder_kind: str,
        scheduled_for: date,
        db: Session,
        manual: bool = False,
        sent_by: str | None = None,
    ) -> LoanReminder:
        """Send an idempotent reminder without initiating a payment."""
        existing = (
            db.query(LoanReminder)
            .filter(
                LoanReminder.loan_id == loan.id,
                LoanReminder.reminder_kind == reminder_kind,
                LoanReminder.scheduled_for == scheduled_for,
            )
            .first()
        )
        if existing and existing.status == "sent":
            return existing
        reminder = existing or LoanReminder(
            loan_id=loan.id,
            reminder_kind=reminder_kind,
            scheduled_for=scheduled_for,
            status="pending",
            manual=manual,
        )
        if not existing:
            db.add(reminder)
            db.commit()
            db.refresh(reminder)

        from app.config import get_settings

        ussd_code = get_settings().agroos_ussd_code.strip() or "*919*4020#"
        due_date = (
            loan.expected_repayment_date.strftime("%d %b %Y")
            if loan.expected_repayment_date
            else "the agreed date"
        )
        message = (
            f"AgroOS: Loan #{loan.id} repayment of GHS {loan.amount:.2f} is due "
            f"{due_date}. Dial {ussd_code} and choose Repay Loan. Never share your OTP."
        )
        if not has_sms_consent(farmer):
            reminder.status = NO_CONSENT_STATUS
            reminder.error = NO_CONSENT_MESSAGE
            self._skip_no_consent(db=db, cooperative_id=farmer.cooperative_id, body=message, sent_by=sent_by)
            db.commit()
            db.refresh(reminder)
            return reminder
        reminder.attempts += 1
        result = await self.sms.send_sms(
            recipient=farmer.phone,
            message=message,
        )
        reminder.status = "sent" if result["success"] else "failed"
        reminder.sent_at = datetime.utcnow() if result["success"] else None
        reminder.error = None if result["success"] else result.get("message")
        provider_ref = result.get("raw", {}).get("data")
        reminder.provider_reference = str(provider_ref) if provider_ref else None
        self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=farmer.cooperative_id,
            recipients_count=1,
            body=message,
            provider_ref=reminder.provider_reference,
            sent_by=sent_by,
            status=reminder.status,
        )
        db.commit()
        db.refresh(reminder)
        return reminder

    async def send_payment_action_required(
        self,
        farmer: Farmer,
        amount: float,
        reference: str,
        db: Session,
        sent_by: str | None = None,
    ) -> dict:
        """Tell the payer how to resume an OTP-gated request on their phone."""
        from app.config import get_settings

        ussd_code = get_settings().agroos_ussd_code.strip() or "*919*4020#"
        message = (
            f"AgroOS: Complete your GHS {amount:.2f} payment on your phone. "
            f"Dial {ussd_code} and choose Complete Pending Payment. "
            "Never share your OTP with cooperative staff."
        )
        if not has_sms_consent(farmer):
            return self._skip_no_consent(db=db, cooperative_id=farmer.cooperative_id, body=message, sent_by=sent_by, provider_ref=reference)
        result = await self.sms.send_sms(
            recipient=farmer.phone,
            message=message,
        )
        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=farmer.cooperative_id,
            recipients_count=1,
            body=message,
            provider_ref=reference,
            sent_by=sent_by,
            status="sent" if result["success"] else "failed",
        )
        return {"success": result["success"], "log_id": log.id}

    async def send_settlement_statement(
        self,
        *,
        settlement: SettlementRun,
        line: SettlementLine,
        db: Session,
        sent_by: str | None = None,
    ) -> dict:
        """Send the immutable gross/deduction/net statement after payout."""
        farmer = line.membership
        message = (
            f"AgroOS settlement #{settlement.id}: Gross GHS "
            f"{line.gross_amount:.2f}, deductions GHS "
            f"{line.deductions_total:.2f}, paid GHS {line.net_amount:.2f}. "
            f"Ref: {line.payout_reference}"
        )[:160]
        if not has_sms_consent(farmer):
            return self._skip_no_consent(db=db, cooperative_id=settlement.cooperative_id, body=message, sent_by=sent_by)
        result = await self.sms.send_sms(
            recipient=farmer.phone,
            message=message,
        )
        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=settlement.cooperative_id,
            recipients_count=1,
            body=message,
            provider_ref=result.get("provider_ref"),
            sent_by=sent_by,
            status="sent" if result["success"] else "failed",
        )
        return {
            "success": result["success"],
            "message": result.get("message", ""),
            "log_id": log.id,
        }

    async def broadcast_to_cooperative(
        self,
        cooperative_id: int,
        message: str,
        db: Session,
        sent_by: str | None = None,
        active_only: bool = True,
    ) -> dict:
        """
        Send a bulk SMS to all (active) members of a cooperative.
        Returns total recipients, successes, and failures.
        """
        from app.models.models import CooperativeMembership as Farmer
        from app.models.models import MembershipStatus

        query = db.query(Farmer).filter(Farmer.cooperative_id == cooperative_id)
        if active_only:
            query = query.filter(Farmer.membership_status == MembershipStatus.active)
        query = query.filter(Farmer.sms_consent.is_(True))

        farmers = query.all()
        if not farmers:
            return {"success": True, "recipients_count": 0, "message": "No active members found."}

        phones = [f.phone for f in farmers]
        result = await self._send_within_quota(
            db,
            cooperative_id,
            len(phones),
            lambda: self.sms.send_bulk_sms(recipients=phones, message=message),
        )

        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=cooperative_id,
            recipients_count=len(farmers),
            body=message,
            sent_by=sent_by,
            provider_ref=result.get("provider_ref"),
            status="sent" if result["success"] else "partial_fail",
        )

        return {
            "success": result["success"],
            "recipients_count": len(farmers),
            "message": result["message"],
            "log_id": log.id,
        }

    async def send_dues_reminder_to_cooperative(
        self,
        cooperative_id: int,
        amount: float,
        due_date: str,
        db: Session,
        sent_by: str | None = None,
    ) -> dict:
        """
        Send dues reminder to ALL active members of a cooperative in one call.
        """
        from app.config import get_settings
        from app.models.models import CooperativeMembership as Farmer
        from app.models.models import MembershipStatus

        settings = get_settings()
        ussd_code = settings.agroos_ussd_code.strip() or "*919*4020#"

        farmers = (
            db.query(Farmer)
            .filter(
                Farmer.cooperative_id == cooperative_id,
                Farmer.membership_status == MembershipStatus.active,
                Farmer.sms_consent.is_(True),
            )
            .all()
        )
        if not farmers:
            return {"success": True, "recipients_count": 0, "message": "No active members."}

        common_message = (
            f"Your cooperative dues of GHS {amount:.2f} are due by {due_date}. "
            f"Dial {ussd_code} and choose Pay Dues. - AgroOS"
        )

        phones = [f.phone for f in farmers]
        result = await self._send_within_quota(
            db,
            cooperative_id,
            len(phones),
            lambda: self.sms.send_bulk_sms(recipients=phones, message=common_message),
        )

        log = self._log(
            db=db,
            message_type=MessageType.sms,
            cooperative_id=cooperative_id,
            recipients_count=len(farmers),
            body=f"Dues reminder: GHS {amount:.2f} due by {due_date}",
            sent_by=sent_by,
            provider_ref=result.get("provider_ref"),
            status="sent" if result["success"] else "partial_fail",
        )

        return {
            "success": result["success"],
            "recipients_count": len(farmers),
            "message": result["message"],
            "log_id": log.id,
        }

    async def send_notices(
        self,
        *,
        recipients: list[str],
        message: str,
        db: Session,
        cooperative_id: int,
    ) -> dict:
        """Text people about something that was already saved.

        Never raises, because a missing SMS must not undo or fail the record it
        is about. When the quota cannot cover everyone, nobody is texted and the
        skipped send is logged.
        """
        if not recipients:
            return {"sent": 0, "message": "Nobody to text."}
        try:
            entitlements.reserve_sms(db, cooperative_id, len(recipients))
        except entitlements.EntitlementError as exc:
            self._log(
                db=db,
                message_type=MessageType.sms,
                cooperative_id=cooperative_id,
                recipients_count=0,
                body=message,
                status=NO_QUOTA_STATUS,
            )
            return {"sent": 0, "message": exc.detail["message"]}
        sent = refused = 0
        for recipient in recipients:
            try:
                result = await self.send_single_sms(
                    recipient=recipient,
                    message=message,
                    db=db,
                    cooperative_id=cooperative_id,
                )
            except Exception:
                logger.exception("SMS notice failed for cooperative %s", cooperative_id)
                continue
            if result["success"]:
                sent += 1
            elif not result.get("outcome_unknown"):
                refused += 1
        if refused:
            entitlements.release_sms(db, cooperative_id, refused)
        return {"sent": sent, "message": f"{sent} of {len(recipients)} SMS sent."}

    async def send_single_sms(
        self,
        recipient: str,
        message: str,
        db: Session | None = None,
        cooperative_id: int | None = None,
    ) -> dict:
        """Send a single SMS without a farmer object. Not counted in the quota."""
        result = await self.sms.send_sms(
            recipient=recipient,
            message=message,
        )
        if db is not None:
            self._log(
                db=db,
                message_type=MessageType.sms,
                cooperative_id=cooperative_id,
                recipients_count=1,
                body=message,
                provider_ref=result.get("raw", {}).get("data"),
                status="sent" if result["success"] else "failed",
            )
        return result

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _log(
        self,
        db: Session,
        message_type: MessageType,
        cooperative_id: int | None,
        recipients_count: int,
        body: str,
        provider_ref: str | None = None,
        sent_by: str | None = None,
        status: str = "sent",
    ) -> CommunicationLog:
        """Persist a CommunicationLog record and return it."""
        log = CommunicationLog(
            message_type=message_type,
            cooperative_id=cooperative_id,
            recipients_count=recipients_count,
            body=body,
            provider_ref=provider_ref,
            sent_by=sent_by,
            status=status,
            sent_at=datetime.utcnow(),
        )
        db.add(log)
        db.commit()
        db.refresh(log)
        return log
