from django.db import models

# Create your models here.
from django.db import models
from django.core.validators import MinValueValidator
from decimal import Decimal
from adminapp.models import SchemeType, Category, Purposeofloan, OfferType, ProductType
from goldloan.general.general_function import fetch_customer_mobile


class GoldLoan(models.Model):

    class Duration(models.TextChoices):
        DAYS = "DAYS", "Days"
        MONTHS = "MONTHS", "Months"
        YEARS = "YEARS", "Years"

    # ── Choices ───────────────────────────────────────────────────


    class PaymentBasis(models.TextChoices):
        MONTHLY = "MONTHLY", "Monthly"
        QUARTERLY = "QUARTERLY", "Quarterly"
        BULLET = "BULLET", "Bullet"

    class ApprovalStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        

    # ── Header ────────────────────────────────────────────────────
    branch = models.CharField(
        max_length=100, null=True, blank=True, help_text="Branch code or id"
    )
    gold_rate_per_gram = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Gold Rate (per gm) — snapshotted at loan creation",
    )
    packet_sl_number = models.CharField(
        max_length=20, null=True, blank=True, help_text="Auto-incremented   tag e.g. 0001, 0002"
    )
    # ── Row 1 ─────────────────────────────────────────────────────
    scheme_type = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text="Admin module scheme model id or code",
    )
    scheme_fkey = models.ForeignKey(
        SchemeType, on_delete=models.SET_NULL, null=True, blank=True
    )
    loan_date = models.DateField(null=True, blank=True)
    form_number = models.CharField(max_length=50, unique=True, null=True, blank=True)
    customer = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        help_text="Customer id or user_code from Customer module",
    )
    customer_id = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text="Customer id or user_code from Customer module",
    )
    customer_code = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text="Customer code or user_code from Customer module",
    )
    # ── Row 2 ─────────────────────────────────────────────────────
    active_loan_count = models.PositiveSmallIntegerField(
        default=0, null=True, blank=True
    )
    purpose_of_loan = models.TextField(null=True, blank=True)
    # category = models.CharField(max_length=100, blank=True)
    category_id = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="category",
    )
    # sub_category = models.CharField(max_length=100, blank=True)
    sub_category_id = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sub_category",
    )

    customer_mobile = models.CharField(max_length=15, null=True, blank=True)
    # ── Row 3 ─────────────────────────────────────────────────────
    product_type = models.ForeignKey(
        ProductType,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    gold_loan_number = models.CharField(max_length=50, null=True, blank=True)

    # ── Auto-generate gold_loan_number ────────────────────────────

    parent_gl_number = models.CharField(
        max_length=50, null=True, blank=True, help_text="Parent GL No."
    )
    offer_type = models.CharField(max_length=200, null=True, blank=True)

    # ── Row 4 ─────────────────────────────────────────────────────
    offer_reference_number = models.CharField(max_length=100, null=True, blank=True)
    payment_basis = models.CharField(
        max_length=20, choices=PaymentBasis.choices, null=True, blank=True
    )
    duration = models.CharField(
        max_length=300, choices=Duration.choices, null=True, blank=True
    )

    duration_data = models.CharField(
        max_length=300, blank=True, help_text="Admin module duration model id or code"
    )

    outstanding = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        null=True,
        blank=True,
        help_text="Outstanding balance from a previous/linked loan",
    )

    # ── Bottom — Amounts ──────────────────────────────────────────
    required_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    eligible_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    approved_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    net_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    total_requested_amount = models.DecimalField(
            max_digits=12, decimal_places=2, null=True, blank=True
        )

    # ── Bottom — Approval ─────────────────────────────────────────
    approved_by = models.CharField(max_length=200, null=True, blank=True)
    approved_by_id = models.CharField(max_length=50, null=True, blank=True, help_text="User ID of approver from auth project")  
    canvased_by = models.CharField(max_length=200, null=True, blank=True)
    canvased_by_id = models.CharField(
        max_length=50, null=True, blank=True, help_text="User ID of canvasser from auth project"
    )
    instr_number = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text="Instrument / Instruction Number",
    )

    created_by = models.CharField(
        max_length=50, null=True, blank=True, help_text="User ID from auth project"
    )
    created_by_id = models.CharField(max_length=200, null=True, blank=True)
    # ── Audit ─────────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        # Fetch customer mobile if not already stored
        if self.customer_id and not self.customer_mobile:
            mobile = fetch_customer_mobile(self.customer_id)
            if mobile:
                self.customer_mobile = mobile

        # form_number is generated at loan creation time
        if not self.form_number:
            last_loan = GoldLoan.objects.order_by("id").last()
            next_id = (last_loan.id + 1) if last_loan else 1
            new_form_number = f"FM{next_id:04d}"
            while GoldLoan.objects.filter(form_number=new_form_number).exists():
                next_id += 1
                new_form_number = f"FM{next_id:04d}"
            self.form_number = new_form_number

        # NOTE: gold_loan_number is NOT generated here.
        # It is assigned only when the loan is APPROVED
        # (see GoldLoanApprovalPostAPIView).
        super().save(*args, **kwargs)

    @staticmethod
    def generate_loan_number():
        """Generate the next unique GL-prefixed loan number (e.g. GL0042).
        Called at approval time only.
        """
        last = GoldLoan.objects.order_by("id").last()
        next_id = (last.id + 1) if last else 1
        code = f"GL{next_id:04d}"
        while GoldLoan.objects.filter(gold_loan_number=code).exists():
            next_id += 1
            code = f"GL{next_id:04d}"
        return code


class GoldLoanItem(models.Model):

    class GoldType(models.TextChoices):
        K22 = "22K", "22K"
        K18 = "18K", "18K"
        K24 = "24K", "24K"

    class NatureOfItem(models.TextChoices):
        WITH_STONE = "WITH_STONE", "With Stone"
        PLAIN = "PLAIN", "Plain"
        STUDDED = "STUDDED", "Studded"

    # ── Parent Loan ───────────────────────────────────────────────
    loan = models.ForeignKey(GoldLoan, on_delete=models.CASCADE, related_name="items")

    # ── Packet Identity ───────────────────────────────────────────
    # packet_serial_number = models.CharField(
    #     max_length=20, null=True, blank=True, help_text="Auto-incremented tag e.g. 0001, 0002"
    # )

    # ── Item Details ──────────────────────────────────────────────
    gold_type = models.CharField(
        max_length=20, choices=GoldType.choices, null=True, blank=True
    )
    nature_of_item = models.CharField(
        max_length=20, choices=NatureOfItem.choices, null=True, blank=True
    )
    item_name = models.CharField(
        max_length=100, null=True, blank=True, help_text="e.g. Chain, Ring"
    )
    number_of_items = models.IntegerField(default=0, null=True, blank=True)

    # ── Weights (gm) ──────────────────────────────────────────────
    gross_weight = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
        null=True,
        blank=True,
        help_text="Total weight including stone",
    )
    stone_weight = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        default=Decimal("0.000"),
        null=True,
        blank=True,
        help_text="Weight of stone / non-gold part",
    )
    less_weight = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        default=Decimal("0.000"),
        null=True,
        blank=True,
        help_text="Any additional deduction",
    )
    net_weight = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        editable=False,
        null=True,
        blank=True,
        help_text="Auto-calculated: Gross − Stone − Less",
    )

    remark = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def save(self, *args, **kwargs):
        # Net weight is always derived — never stored manually
        self.net_weight = self.gross_weight - self.stone_weight - self.less_weight
        super().save(*args, **kwargs)


class GoldLoanItemImage(models.Model):
    item = models.ForeignKey(
        GoldLoanItem, on_delete=models.CASCADE, related_name="images"
    )
    image = models.CharField(
        max_length=500,
        help_text="Relative file path returned by the upload API. e.g. 'gold_loan/items/abc123.jpg'"
    )
    label = models.CharField(
        max_length=10, blank=True, help_text="Display label e.g. IMG1, IMG2"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)



# TEST MODELS FOR GOLD LOAN MODULE

# ═══════════════════════════════════════════════════════════════
#  GoldLoanTest  — Test tab
#  One test record per loan (OneToOne with GoldLoan)
# ═══════════════════════════════════════════════════════════════


class GoldLoanTest(models.Model):

    class TestResult(models.TextChoices):
        PASS = "PASS", "Pass"
        FAIL = "FAIL", "Fail"
        PENDING = "PENDING", "Pending"

    # ── Parent ────────────────────────────────────────────────
    loan = models.ForeignKey(GoldLoan, on_delete=models.CASCADE, related_name="test")
    item = models.ForeignKey(
        GoldLoanItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="test_item"
    )
    # ── Header Row ────────────────────────────────────────────
    
    # test_result = models.CharField(
    #     max_length=10, choices=TestResult.choices, null=True, blank=True
    # )

    # ── Tests Performed (checkboxes) ──────────────────────────
    acid_test = models.BooleanField(default=False)
    sound_test = models.BooleanField(default=False)
    weight_test = models.BooleanField(default=False)
    other_tests = models.BooleanField(default=False)

    # ── Verification (Yes/No radios) ──────────────────────────
    purity_confirmed = models.BooleanField(default=True)
    net_weight_verified = models.BooleanField(default=True)
    stone_deduction_verified = models.BooleanField(default=True)

    # ── Remarks ───────────────────────────────────────────────
    remarks = models.TextField(null=True, blank=True)

    # ── Audit ─────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class TestPendingData(models.Model):
    loan = models.ForeignKey(GoldLoan, on_delete=models.CASCADE, related_name="test_pending_data")
    appraiser_id = models.IntegerField(
        null=True, blank=True, help_text="User ID of appraiser from auth project"
    )
    appraiser_name = models.CharField(max_length=200, null=True, blank=True)
    test_date = models.DateTimeField(null=True, blank=True)

class GoldLoanApproval(models.Model):

    class ApprovalStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        # PENDING_FOR_APPROVAL = 'PENDING_FOR_APPROVAL','Pending_for_approval'
        APPROVAL_REQUESTED= 'APPROVAL REQUESTED','Approval_requested'

    class LoanStatus(models.TextChoices):
        PENDING             = "PENDING",             "Pending"
        ACTIVE              = "ACTIVE",              "Active"
        CLOSED              = "CLOSED",              "Closed"
        FINANCIALLY_CLOSED  = "FINANCIALLY_CLOSED",  "Financially Closed"
        OVERDUE             = "OVERDUE",             "Overdue"
        REJECTED            = "REJECTED",            "Rejected"
        CANCELLED           = "CANCELLED",           "Cancelled"

    class PaymentMode(models.TextChoices):
        CASH = "CASH", "Cash"
        BANK = "BANK", "Bank Transfer"

    # ── Parent ────────────────────────────────────────────────
    loan = models.OneToOneField(
        GoldLoan, on_delete=models.CASCADE, related_name="approval"
    )

    # ── Status ────────────────────────────────────────────────
    approval_status = models.CharField(
        max_length=20, choices=ApprovalStatus.choices, null=True, blank=True
    )
    loan_status = models.CharField(
        max_length=20,
        choices=LoanStatus.choices,
        default="PENDING",
        null=True,
        blank=True,
    )
    recommendation = models.TextField(null=True, blank=True)
    remarks = models.TextField(null=True, blank=True)
    canvassed_by_remarks = models.TextField(null=True, blank=True)

    approval_date = models.DateField(null=True, blank=True)

    # ── Disbursement Payment Mode ──────────────────────────────
    payment_mode = models.CharField(
        max_length=20,
        choices=PaymentMode.choices,
        null=True,
        blank=True,
        help_text="Mode of loan disbursement payment: Cash or Bank Transfer",
    )

    # ── Audit ─────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    disbursement_account = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        help_text="Bank account selected for disbursement when payment_mode=BANK",
    )

    class Meta:
        verbose_name = "Gold Loan Approval"


class GoldLoanCharges(models.Model):

    class PaymentMode(models.TextChoices):
        CASH = "CASH", "Cash"
        BANK = "BANK", "Bank Transfer"

    class ApprovalMethod(models.TextChoices):
        OTP = "OTP", "OTP to Customer"
        HIGHER_AUTHORITY = "HIGHER_AUTHORITY", "Approval by Higher Authority"

    # ── Parent ────────────────────────────────────────────────
    loan = models.OneToOneField(
        GoldLoan, on_delete=models.CASCADE, related_name="charges"
    )

    # ── Charges (manual inputs) ───────────────────────────────
    token_charges = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        null=True,
        blank=True,
        help_text="Token Charges",
    )
    processing_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        null=True,
        blank=True,
        help_text="Processing Fee",
    )
    admin_charges = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        null=True,
        blank=True,
        help_text="Admin Charges",
    )
    additional_charges = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        null=True,
        blank=True,
        help_text="Additional Charges",
    )

    # ── Auto Calculated (read-only on UI) ─────────────────────
    total_charges = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
        null=True,
        blank=True,
        help_text="Auto: token + processing + admin",
    )
    net_disbursed_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
        null=True,
        blank=True,
        help_text="Auto: approved_amount - total_charges",
    )

    # ── Payment & Approval ────────────────────────────────────
    payment_mode = models.CharField(
        max_length=20, choices=PaymentMode.choices, null=True, blank=True
    )
    approval_method = models.CharField(
        max_length=20,
        choices=ApprovalMethod.choices,
        default=ApprovalMethod.OTP,
        null=True,
        blank=True,
    )

    # ── Audit ─────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Gold Loan Charges"



class GoldLoanInstallment(models.Model):
    """
    One row per EMI month for a gold loan.
    Auto-generated when loan is APPROVED based on approved_amount and duration.

    Key logic:
    - `active_slab` records WHICH interest slab rate was used to calculate
      this installment's interest. Only updated when a slab changes and
      interest is recalculated — NOT updated every day.
    - `overdue_days` is NOT stored — calculate on the fly:
        (today - due_date).days  [only meaningful when status=OVERDUE]
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PARTIAL = "PARTIAL", "Partial"
        PAID    = "PAID",    "Paid"
        OVERDUE = "OVERDUE", "Overdue"

    # ── Parent Loan ───────────────────────────────────────────
    loan = models.ForeignKey(
        GoldLoan, on_delete=models.CASCADE, related_name="installments"
    )

    # ── Schedule ──────────────────────────────────────────────
    installment_number = models.IntegerField(
        help_text="Month number: 1 = first EMI, 2 = second EMI, etc."
    )
    due_date = models.DateField(
        help_text="The scheduled date by which this EMI must be paid"
    )

    # ── Amounts ───────────────────────────────────────────────
    principal_amount = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Principal portion of this EMI"
    )
    interest_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"),
        help_text="Interest computed from the active slab's interest_rate"
    )
    penal_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"),
        help_text="Penal charge computed from active slab's penal_rate (0 if not overdue)"
    )
    emi_amount = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Total due = principal + interest + penal"
    )

    # ── Payment Tracking ──────────────────────────────────────
    amount_paid = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"),
        help_text="Cumulative amount paid by the customer towards this EMI"
    )
    balance_due = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Remaining amount = emi_amount - amount_paid"
    )

    # ── Status & Slab ─────────────────────────────────────────
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    active_slab = models.ForeignKey(
        "adminapp.SchemeInterestSlab",
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name="installments",
        help_text="The interest slab used to calculate this EMI's interest. "
                  "Updated only when a slab change triggers recalculation."
    )

    # ── Audit ─────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["installment_number"]
        unique_together = ["loan", "installment_number"]

    @property
    def overdue_days(self):
        """
        Dynamically calculated — NOT stored in DB.
        Returns 0 if not yet overdue.
        """
        from django.utils import timezone
        today = timezone.now().date()
        if self.status in [self.Status.OVERDUE, self.Status.PARTIAL] and today > self.due_date:
            return (today - self.due_date).days
        return 0

    def __str__(self):
        return f"{self.loan.gold_loan_number} — EMI #{self.installment_number} ({self.status})"


class GoldLoanRepayment(models.Model):
    """
    Records every raw payment transaction made by the customer.
    Each payment runs the waterfall allocation logic to distribute
    the amount across pending/overdue GoldLoanInstallment rows.
    """

    class PaymentMode(models.TextChoices):
        CASH          = "CASH",          "Cash"
        BANK_TRANSFER = "BANK_TRANSFER", "Bank Transfer"
        UPI           = "UPI",           "UPI"
        CARD          = "CARD",          "Card"
        CHEQUE        = "CHEQUE",        "Cheque"

    # ── Parent Loan ───────────────────────────────────────────
    loan = models.ForeignKey(
        GoldLoan, on_delete=models.CASCADE, related_name="repayments"
    )

    # ── Payment Details ───────────────────────────────────────
    payment_date = models.DateField(
        help_text="The date on which the payment was physically received"
    )
    amount_paid = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Total amount received from the customer in this transaction"
    )
    payment_mode = models.CharField(
        max_length=20, choices=PaymentMode.choices
    )
    transaction_reference = models.CharField(
        max_length=100, null=True, blank=True,
        help_text="UTR number, cheque number, or UPI reference ID"
    )
    remarks = models.TextField(
        null=True, blank=True,
        help_text="Optional notes e.g. 'April + partial May EMI'"
    )
    received_by = models.CharField(
        max_length=100, null=True, blank=True,
        help_text="Staff member ID or name who collected the payment"
    )

    # ── Overdue tracking ────────────────────────────────────────────
    days_elapsed = models.IntegerField(
        null=True, blank=True,
        help_text="Overdue days from EMI due date at time of payment. 0 = paid on time."
    )
    penal_charge_collected = models.DecimalField(
        max_digits=10, decimal_places=2,
        default=0, null=True, blank=True,
        help_text=(
            "RBI-compliant penal charge collected for this payment. "
            "Flat fixed amount (not interest) — only for EMI loan type. "
            "0.00 for Regular (Bullet) loans and on-time payments."
        )
    )

    # ── Audit ─────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.loan.gold_loan_number} — ₹{self.amount_paid} on {self.payment_date}"


class LoanActiveSlabSnapshot(models.Model):
    """
    Tracks which interest slab is currently active on a loan.
    A NEW entry is always created when the slab changes — old entries are NEVER deleted.
    This gives a full audit trail of every slab change.

    Flow:
      Loan Approved       → Entry 1: Slab 1, is_current=True,  reason=LOAN_APPROVED
      EMI goes overdue    → Entry 1: is_current=False, deactivated_on=today
                         → Entry 2: new slab, is_current=True, reason=OVERDUE
      Overdue fully paid  → Entry 2: is_current=False, deactivated_on=today
                         → Entry 3: Slab 1, is_current=True,  reason=PAYMENT_CLEARED
    """

    class Reason(models.TextChoices):
        LOAN_APPROVED   = "LOAN_APPROVED",   "Loan Approved"
        OVERDUE         = "OVERDUE",         "EMI Overdue — Slab Escalated"
        PAYMENT_CLEARED = "PAYMENT_CLEARED", "Overdue Cleared — Slab Reverted"

    # ── Parent Loan ───────────────────────────────────────────
    loan = models.ForeignKey(
        GoldLoan, on_delete=models.CASCADE, related_name="slab_snapshots"
    )

    # ── Slab Reference ────────────────────────────────────────
    slab = models.ForeignKey(
        "adminapp.SchemeInterestSlab",
        on_delete=models.PROTECT,       # Never allow deleting a slab that has history
        related_name="loan_snapshots",
        help_text="The interest slab that became active for this loan"
    )

    # ── Active Period ─────────────────────────────────────────
    activated_on = models.DateField(
        help_text="Date this slab became active for the loan"
    )
    deactivated_on = models.DateField(
        null=True, blank=True,
        help_text="Date this slab was replaced. Null means still active."
    )
    is_current = models.BooleanField(
        default=True,
        help_text="True for the currently active slab. Only ONE row per loan should be True."
    )

    # ── Reason ────────────────────────────────────────────────
    reason = models.CharField(
        max_length=20, choices=Reason.choices,
        help_text="Why did this slab change?"
    )

    # ── Audit ─────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-activated_on"]

    def __str__(self):
        state = "ACTIVE" if self.is_current else "CLOSED"
        return (
            f"{self.loan.gold_loan_number} — {self.slab} "
            f"[{state}] from {self.activated_on}"
        )

class LiveGoldRate(models.Model):
    """
    Stores the live gold rate per gram set by the admin.
    Multiple records are kept for audit history.
    The record with is_active=True (and latest created_at) is the effective rate.
    """
    rate           = models.CharField(max_length=12, help_text="Gold rate per gram (e.g. '6200')")
    effective_date = models.DateField(null=True, blank=True, help_text="Date from which this rate is effective")
    is_active      = models.BooleanField(default=True, help_text="Whether this rate is currently active")
    remarks        = models.TextField(null=True, blank=True, help_text="Optional admin notes")
    created_at     = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at     = models.DateTimeField(auto_now=True, null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Live Gold Rate'

    def __str__(self):
        return f"₹{self.rate}/g — {self.effective_date} ({'Active' if self.is_active else 'Inactive'})"



class Nominee(models.Model):

    class BankDocumentType(models.TextChoices):
        PASSBOOK = "Passbook", "Passbook"
        SELF_DECLARATION = "Self_Declaration", "Self Declaration"
    
    class RelationShipWithBorrowe(models.TextChoices):
        FATHER = "Father", "Father"
        MOTHER = "Mother", "Mother"
        SPOUSE = "Spouse", "Spouse"
        SON = "Son", "Son"
        DAUGHTER = "Daughter", "Daughter"
        BROTHER = "Brother", "Brother"
        SISTER = "Sister", "Sister"
        GRANDFATHER = "Grandfather", "Grandfather"
        GRANDMOTHER = "Grandmother", "Grandmother"
        UNCLE = "Uncle", "Uncle"
        AUNT = "Aunt", "Aunt"
        NEPHEW = "Nephew", "Nephew"

    class Gender(models.TextChoices):
        MALE = "Male", "Male"
        FEMALE = "Female", "Female"
        OTHER = "Other", "Other"

    class IDProofType(models.TextChoices):

        AADHAAR = "Aadhaar", "Aadhaar Card"
        PAN = "PAN", "PAN Card"
        PASSPORT = "Passport", "Passport"
        VOTER_ID = "Voter_ID", "Voter ID"
        DRIVING_LICENSE = "Driving_License", "Driving License"
        NREGA_JOB_CARD = "NREGA_Job_Card", "NREGA Job Card"
        GOVT_ID = "Government_ID", "Government Issued ID"
        CKYC = "CKYC", "CKYC"
        OTHER = "Other", "Other"

    loan = models.ForeignKey(GoldLoan, on_delete=models.CASCADE, related_name="gl_nominee")
    nominee_name = models.CharField(max_length=500) 
    age = models.FloatField(default=0, null=True, blank=True)
    email = models.EmailField(max_length=300, null=True, blank=True)
    relationship_with_borrower = models.CharField(max_length=100,choices=RelationShipWithBorrowe.choices,default=RelationShipWithBorrowe.FATHER)
    gender = models.CharField(max_length=200, choices=Gender.choices, null=True, blank=True)
    occupation = models.TextField(null=True, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    mobile_number = models.CharField(max_length=300, null=True, blank=True)
    house_name = models.CharField(max_length=500, null=True, blank=True)
    house_number = models.CharField(max_length=500, null=True, blank=True)
    road = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        verbose_name="Road / Lane / Area / Via / Place",
    )
    landmark = models.CharField(max_length=500, null=True, blank=True)
    locality = models.CharField(max_length=500, null=True, blank=True)
    pincode = models.CharField(max_length=100, null=True, blank=True)
    post_office = models.CharField(max_length=300, null=True, blank=True)
    district = models.CharField(max_length=300, null=True, blank=True)
    state = models.CharField(max_length=300, null=True, blank=True)
    country = models.CharField(max_length=300, null=True, blank=True)
    nominee_photo = models.TextField(null=True, blank=True)
    id_proofs_details = models.JSONField(
        default=list,
        blank=True,
        null=True,
        help_text="List of uploaded nominee documents"
    )
    bank_documents = models.JSONField(
        default=list,
        blank=True,
        null=True,
        help_text="List of bank documents"
    )
    bank_name = models.CharField(max_length=500, null=True, blank=True)
    branch_name = models.CharField(max_length=500, null=True, blank=True)
    account_number = models.CharField(max_length=500, null=True, blank=True)
    confirm_account_number = models.CharField(max_length=500, null=True, blank=True)
    ifsc_code = models.CharField(max_length=500, null=True, blank=True)



# ═══════════════════════════════════════════════════════════════
#  GoldLoanClosure  — Records closure transaction details
# ═══════════════════════════════════════════════════════════════

class GoldLoanClosure(models.Model):
    """
    Records the closure event for a gold loan.

    Same-branch closure:
        - closure_type = SAME_BRANCH
        - amount_paid  = full final_closure_amount
        - hold_amount  = 0
        - loan_status  → CLOSED

    Different-branch closure:
        - closure_type = DIFFERENT_BRANCH
        - amount_paid  = final_closure_amount - hold_amount (default ₹1000)
        - hold_amount  = 1000 (withheld until customer visits original branch)
        - loan_status  → FINANCIALLY_CLOSED
        - Customer must visit original branch to complete pledge release
    """

    class ClosureType(models.TextChoices):
        SAME_BRANCH      = "SAME_BRANCH",      "Same Branch"
        DIFFERENT_BRANCH = "DIFFERENT_BRANCH", "Different Branch"

    class PaymentMode(models.TextChoices):
        CASH          = "CASH",          "Cash"
        BANK_TRANSFER = "BANK_TRANSFER", "Bank Transfer"
        UPI           = "UPI",           "UPI"
        CARD          = "CARD",          "Card"

    # ── Parent Loan ───────────────────────────────────────────
    loan = models.OneToOneField(
        GoldLoan, on_delete=models.CASCADE, related_name="closure"
    )

    # ── Closure Details ───────────────────────────────────────
    closure_type       = models.CharField(max_length=20, choices=ClosureType.choices)
    original_branch    = models.CharField(max_length=200, help_text="Branch where loan was originally taken")
    closing_branch     = models.CharField(max_length=200, help_text="Branch where closure payment was collected")

    # ── Amounts ───────────────────────────────────────────────
    final_closure_amount = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Total closure amount = outstanding + interest + penal"
    )
    hold_amount = models.DecimalField(
        max_digits=10, decimal_places=2,
        default=Decimal("0.00"),
        help_text="Amount withheld for inter-branch closure (₹1000). 0 for same-branch."
    )
    amount_paid = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Actual amount received = final_closure_amount - hold_amount"
    )

    # ── Payment ───────────────────────────────────────────────
    payment_mode        = models.CharField(max_length=20, choices=PaymentMode.choices)
    payment_date        = models.DateField()
    transaction_reference = models.CharField(max_length=100, null=True, blank=True)
    remarks             = models.TextField(null=True, blank=True)
    received_by         = models.CharField(max_length=100, null=True, blank=True)
    receipt_number      = models.CharField(max_length=50, null=True, blank=True, unique=True)
    is_confirmed        = models.BooleanField(default=False)

    # ── Audit ─────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Gold Loan Closure"


# ═══════════════════════════════════════════════════════════════
#  GoldLoanPledgeRelease  — Records the physical gold handover
# ═══════════════════════════════════════════════════════════════

class GoldLoanPledgeRelease(models.Model):
    """
    Records the final physical release of the gold items back to the customer.
    This should only happen when the loan is fully CLOSED (balance = 0).
    """

    class Status(models.TextChoices):
        PENDING  = "PENDING",  "Pending"
        PENDING_AT_ORIGINAL_BRANCH = "PENDING_AT_ORIGINAL_BRANCH", "Release Pending at Original Branch"
        RELEASED = "RELEASED", "Released"

    # ── Parent Loan ───────────────────────────────────────────
    loan = models.OneToOneField(
        GoldLoan, on_delete=models.CASCADE, related_name="pledge_release"
    )

    status = models.CharField(
        max_length=30, choices=Status.choices, default=Status.PENDING
    )

    # ── Verifications ─────────────────────────────────────────
    id_proof_verified = models.BooleanField(
        default=False, help_text="Did the staff verify customer ID?"
    )
    customer_signature_taken = models.BooleanField(
        default=False, help_text="Did the customer sign the release form?"
    )
    gold_packet_verified = models.BooleanField(
        default=False, help_text="Were the items inside the packet verified?"
    )
    release_remarks = models.TextField(
        blank=True, null=True, help_text="Any remarks from the staff"
    )

    # ── Audit ─────────────────────────────────────────────────
    released_by = models.CharField(
        max_length=200, blank=True, null=True, help_text="Name of the staff member"
    )
    release_branch = models.CharField(
        max_length=200, blank=True, null=True, help_text="Branch where it was released"
    )
    release_date = models.DateTimeField(blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Gold Loan Pledge Release"

    # def __str__(self):
    #     return f"{self.loan.gold_loan_number} — {self.closure_type} on {self.payment_date}"

    def __str__(self):
        return f"{self.loan.gold_loan_number} - {self.status}"
