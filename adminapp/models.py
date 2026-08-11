from django.db import models
from decimal import Decimal

# Create your models here.


class SchemeType(models.Model):

    class LoanType(models.TextChoices):
        REGULAR = "REGULAR", "Regular (Bullet)"
        EMI = "EMI", "EMI"

    class SlabStartFrom(models.TextChoices):
        LOAN_DATE = "LOAN_DATE", "Loan Date"
        LAST_PAY_DATE = "LAST_PAY_DATE", "Last Pay Date"

    # ── Basic Info ────────────────────────────────────────────────
    name = models.CharField(max_length=300, null=True, blank=True, help_text="e.g. AGRI GOLD LOAN")
    description = models.TextField(blank=True)
    loan_type = models.CharField(
        max_length=20, choices=LoanType.choices, default=LoanType.REGULAR, null=True, blank=True
    )

    # ── Loan Limits ───────────────────────────────────────────────
    min_interest_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"), null=True, blank=True,
        help_text="Minimum interest amount"
    )
    min_days = models.IntegerField(default=0, null=True, blank=True, help_text="Minimum loan tenure in days")
    min_loan_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, help_text="Minimum loan amount"
    )
    max_loan_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, help_text="Maximum loan amount"
    )
    min_loan_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True,
        help_text="Minimum % of gold value that can be loaned"
    )
    max_loan_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("60.00"), null=True, blank=True,
        help_text="Maximum % of gold value that can be loaned (e.g. 60%)"
    )

    # ── Slab & Repledge Config ────────────────────────────────────
    repledge_after_days = models.IntegerField(
        default=180, null=True, blank=True, help_text="Repledge allowed after X days"
    )
    slab_start_from = models.CharField(
        max_length=20, choices=SlabStartFrom.choices, default=SlabStartFrom.LAST_PAY_DATE,
        null=True, blank=True, help_text="When to start counting overdue days"
    )
    is_blocked = models.BooleanField(default=False, help_text="Block this scheme from being used")
    calculation_days = models.IntegerField(
        default=360, null=True, blank=True, help_text="360 or 365 days for interest calculation"
    )

    # ── Charges (kept from original + new ones) ───────────────────
    token_charges = models.CharField(max_length=200, null=True, blank=True)
    processing_fee = models.CharField(max_length=200, null=True, blank=True)
    admin_charges = models.CharField(max_length=200, null=True, blank=True)
    percentage = models.CharField(max_length=200, null=True, blank=True)
    doc_charge_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    coll_charge_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    other_charges_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    insurance_charges_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    appraisal_charges_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    coll_doc_interest_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    coll_insure_interest_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    collection_interest_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )

    # ── EMI Loan Config ─────────────────────────────────────────
    # Used only when loan_type = EMI.
    # For Regular (Bullet) loans, penal cost is handled by SchemeInterestSlab escalation.
    # For EMI loans, SchemeInterestSlab rows are interpreted as duration brackets:
    #   from_days/to_days = loan duration in months (e.g. 1–12 months → 12% p.a.)
    penal_charge_per_period = models.DecimalField(
        max_digits=10, decimal_places=2,
        default=Decimal("0.00"), null=True, blank=True,
        help_text=(
            "Fixed penal charge (₹) charged once per overdue EMI period. "
            "RBI-compliant: flat fee only, not added to principal, not compounded. "
            "(EMI loan type only)"
        )
    )

    def __str__(self):
        return self.name or f"Scheme {self.id}"


class SchemeInterestSlab(models.Model):
    """
    Stores the interest rate slab rows for a scheme.
    Each SchemeType can have multiple slabs (One-to-Many).
    Slab 1 (lowest slab_number) is always the BASE rate.

    Example rows for a scheme:
      Slab 1: 0-30 days   → 12% + 0%  penal = 12% total
      Slab 2: 31-60 days  → 18% + 0%  penal = 18% total
      Slab 3: 61-120 days → 22% + 0%  penal = 22% total
      Slab 4: 121-180days → 24% + 0%  penal = 24% total
      Slab 5: 181-360days → 24% + 2%  penal = 26% total
    """
    scheme = models.ForeignKey(
        SchemeType, on_delete=models.CASCADE, related_name="interest_slabs"
    )
    slab_number = models.IntegerField(
        help_text="Order of the slab. Slab 1 = base/lowest rate (not overdue)."
    )
    from_days = models.IntegerField(
        default=0, help_text="Overdue days range start (inclusive)"
    )
    to_days = models.IntegerField(
        help_text="Overdue days range end (inclusive)"
    )
    interest_rate = models.DecimalField(
        max_digits=5, decimal_places=2,
        help_text="Annual interest rate in % (e.g. 12.00)"
    )
    penal_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"),
        help_text="Penal % added ON TOP of interest_rate when overdue"
    )

    class Meta:
        ordering = ["slab_number"]
        unique_together = ["scheme", "slab_number"]

    @property
    def total_rate(self):
        """Total effective rate = interest_rate + penal_rate"""
        return self.interest_rate + self.penal_rate

    def __str__(self):
        return (
            f"{self.scheme.name} — Slab {self.slab_number} "
            f"({self.from_days}-{self.to_days} days @ {self.interest_rate}% + {self.penal_rate}% penal)"
        )


class Category(models.Model):
    name = models.CharField(max_length=100, null=True, blank=True, help_text="e.g. Personal")
    parent = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='Category')
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    def __str__(self):
        return self.name or f'Category {self.id}'


class Purposeofloan(models.Model):
    name = models.CharField(max_length=200, null=True, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    def __str__(self):
        return self.name or f'Purpose {self.id}'

    class Meta:
        verbose_name = 'Purpose of Loan'
        verbose_name_plural = 'Purposes of Loan'


class OfferType(models.Model):
    name = models.CharField(max_length=200, null=True, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    def __str__(self):
        return self.name or f'OfferType {self.id}'


class ProductType(models.Model):
    name = models.CharField(max_length=200, null=True, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    def __str__(self):
        return self.name or f'ProductType {self.id}'



# ═══════════════════════════════════════════════════════════════
#  BankAccount  — Admin-managed bank accounts for disbursement
# ═══════════════════════════════════════════════════════════════

class BankAccount(models.Model):

    class AccountType(models.TextChoices):
        CURRENT  = 'Current',  'Current'
        SAVINGS  = 'Savings',  'Savings'
        OVERDRAFT = 'Overdraft', 'Overdraft'

    account_name   = models.CharField(max_length=300, help_text='Display name e.g. Moneyratna - SBI')
    account_number = models.CharField(max_length=30, unique=True, help_text='Full account number')
    bank_name      = models.CharField(max_length=200)
    branch         = models.CharField(max_length=300, null=True, blank=True)
    ifsc_code      = models.CharField(max_length=15, null=True, blank=True)
    account_type   = models.CharField(
        max_length=20, choices=AccountType.choices, default=AccountType.CURRENT
    )
    is_active  = models.BooleanField(default=True, help_text='Only active accounts shown in dropdown')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Bank Account'
        ordering = ['bank_name', 'account_name']

    def __str__(self):
        return f'{self.account_name} ({self.bank_name})'
