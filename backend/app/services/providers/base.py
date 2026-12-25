"""Abstract provider ports for payment and SMS operations."""
from abc import ABC, abstractmethod


class PaymentProvider(ABC):
    """Port for payment operations (collections, disbursements, transfers)."""

    @abstractmethod
    async def initiate_payment(
        self,
        *,
        payer_phone: str,
        amount: float,
        currency: str = "GHS",
        channel: str = "13",
        external_ref: str | None = None,
        otpcode: str | None = None,
        reference: str = "Cooperative dues",
        account_number: str | None = None,
    ) -> dict:
        """Initiate a mobile money payment push. Returns dict with success/outcome."""
        ...

    @abstractmethod
    async def initiate_transfer(
        self,
        *,
        receiver_phone: str,
        amount: float,
        currency: str = "GHS",
        channel: str | None = None,
        external_ref: str | None = None,
        reference: str = "Loan disbursement",
        account_number: str | None = None,
    ) -> dict:
        """Disburse funds to a mobile money wallet."""
        ...

    @abstractmethod
    async def payment_status(
        self, external_ref: str, account_number: str | None = None
    ) -> dict:
        """Check status of a previously initiated payment."""
        ...

    @abstractmethod
    async def transfer_status(
        self,
        reference: str,
        account_number: str | None = None,
        id_type: str = "1",
    ) -> dict:
        """Check status of a transfer/disbursement.

        ``status`` is completed, failed or pending. ``answered`` is true only
        when the provider replied about this transfer, and ``in_progress`` when
        it said the transfer is still under way.
        """
        ...

    @abstractmethod
    async def create_account(
        self,
        *,
        account_name: str,
        currency: str = "GHS",
        api: int = 1,
        callback: str | None = None,
    ) -> dict:
        """Create a sub-wallet/account."""
        ...

    @abstractmethod
    async def internal_transfer(
        self,
        *,
        receiver_account: str,
        amount: float,
        currency: str = "GHS",
        external_ref: str | None = None,
        reference: str = "Internal Transfer",
        from_account_number: str | None = None,
    ) -> dict:
        """Internal wallet-to-wallet transfer."""
        ...

    @abstractmethod
    async def resolve_verified_account(self, cooperative_id: int | None = None) -> tuple[str | None, str | None]:
        """Resolve a verified payout account number. Returns (account_number_or_None, error_message_or_None)."""
        ...

    @abstractmethod
    async def generate_payment_link(
        self,
        *,
        amount: float,
        email: str,
        currency: str = "GHS",
        external_ref: str | None = None,
        callback_url: str | None = None,
        redirect_url: str | None = None,
        reusable: bool = False,
        expiration_minutes: int = 60,
        account_number: str | None = None,
        metadata: dict | None = None,
    ) -> dict:
        """Generate a hosted payment link. Returns dict with url."""
        ...

    @abstractmethod
    async def account_status(self, account_number: str | None = None) -> dict:
        """Get wallet/account balance and status."""
        ...

    @abstractmethod
    def resolve_account_number(self, cooperative_account: str | None = None) -> str:
        """Resolve the account number to use (cooperative wallet or global fallback)."""
        ...

    @abstractmethod
    async def list_transactions(
        self,
        account_number: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 50,
        status: str | None = None,
    ) -> dict:
        """List account transactions from the provider."""
        ...


class SmsProvider(ABC):
    """Port for SMS operations."""

    @abstractmethod
    async def send_sms(self, *, recipient: str, message: str) -> dict:
        """Send a single SMS.

        A failed result carries ``outcome_unknown`` when the message may have
        been sent anyway.
        """
        ...

    @abstractmethod
    async def send_bulk_sms(self, *, recipients: list[str], message: str) -> dict:
        """Send SMS to multiple recipients."""
        ...

    @abstractmethod
    async def diagnose_sms(self) -> dict:
        """Run configuration-only SMS connectivity diagnostics."""
        ...


class EmailProvider(ABC):
    """Port for transactional staff email (invites, password resets) — #248.

    Implementations return ``{"delivered": bool, "channel": str, "message": str}``.
    ``delivered=False`` means the caller must surface the link another way
    (the ``log`` adapter writes it to the application log).
    """

    #: Short identifier reported to the frontend (``log``, ``smtp``, ...).
    channel: str = "unknown"

    @abstractmethod
    def send(self, *, to: str, subject: str, text: str) -> dict:
        """Send a plain-text email synchronously."""
        ...
