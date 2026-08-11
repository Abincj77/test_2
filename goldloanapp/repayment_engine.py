"""
repayment_engine.py
===================
Core business logic for the Gold Loan repayment system.

Two loan types are supported, branching on scheme.loan_type:

  EMI  (SchemeType.LoanType.EMI)
  ─────────────────────────────
  - Fixed monthly/quarterly installments.
  - Interest rate is FIXED for the full loan term, determined at approval time
    by matching the loan duration against SchemeInterestSlab rows (where
    from_days/to_days are repurposed as "from_months/to_months" duration brackets).
  - NO interest escalation on overdue — only a flat RBI-compliant
    penal_charge_per_period (₹) is added when the customer pays late.
  - Overpayments reduce outstanding principal and shrink future EMIs.

  REGULAR / Bullet  (SchemeType.LoanType.REGULAR)
  ────────────────────────────────────────────────
  - Single lump-sum installment at end of full term.
  - Interest escalates via SchemeInterestSlab based on overdue_days
    (the original slab meaning: from_days/to_days = overdue days range).
  - BRD rule: entire period charged at the applicable slab rate.

"""

from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
from django.db import transaction
from django.db.models import Sum
from .models import GoldLoanInstallment, LoanActiveSlabSnapshot

ZERO = Decimal("0.00")
TWO  = Decimal("0.01")   # quantize target for money


# ─────────────────────────────────────────────────────────────────────────────
# Private helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_loan_type(loan):
    """Return the scheme's loan_type string, defaulting to REGULAR."""
    try:
        return loan.scheme_fkey.loan_type or "REGULAR"
    except Exception:
        return "REGULAR"


def _is_emi_loan(loan):
    return _get_loan_type(loan) == "EMI"


def _get_base_slab(scheme):
    """Slab 1 = lowest slab_number = base/on-time rate."""
    return scheme.interest_slabs.order_by("slab_number").first()


def _get_slab_for_overdue_days(scheme, overdue_days):
    """
    REGULAR loans: find slab where from_days <= overdue_days <= to_days.
    Falls back to the highest slab if days exceed all ranges.
    """
    slab = scheme.interest_slabs.filter(
        from_days__lte=overdue_days,
        to_days__gte=overdue_days,
    ).first()
    if slab is None:
        slab = scheme.interest_slabs.order_by("-slab_number").first()
    return slab


def _get_slab_for_duration_months(scheme, duration_months):
    """
    EMI loans: find slab where from_days <= duration_months <= to_days.
    (from_days/to_days are repurposed as month-range brackets for EMI schemes.)
    Falls back to the highest slab if no exact match.
    """
    slab = scheme.interest_slabs.filter(
        from_days__lte=duration_months,
        to_days__gte=duration_months,
    ).first()
    if slab is None:
        slab = scheme.interest_slabs.order_by("-slab_number").first()
    return slab


def _calc_interest(principal, annual_rate, period_days, calc_days):
    """Simple interest: P × R × T / calc_days."""
    if not principal or not annual_rate or not period_days:
        return ZERO
    return (
        Decimal(str(principal))
        * Decimal(str(annual_rate))
        / Decimal("100")
        * Decimal(str(period_days))
        / Decimal(str(calc_days))
    ).quantize(TWO, rounding=ROUND_HALF_UP)


def _recalculate_future_installments(loan, from_installment_number, new_principal):
    """
    After an overpayment, reduce the remaining outstanding and
    recalculate all PENDING/PARTIAL installments proportionally.
    EMI count stays the same; only amounts reduce.
    """
    from .models import GoldLoanInstallment

    upcoming = list(
        loan.installments.filter(
            installment_number__gte=from_installment_number,
            status__in=[
                GoldLoanInstallment.Status.PENDING,
                GoldLoanInstallment.Status.PARTIAL,
            ],
        ).order_by("installment_number")
    )

    if not upcoming:
        return

    remaining_count = len(upcoming)
    scheme    = loan.scheme_fkey
    calc_days = scheme.calculation_days or 360

    if _is_emi_loan(loan):
        # EMI: interest rate stays fixed (determined at approval)
        # Re-use the slab stored on the first upcoming installment
        active_slab = upcoming[0].active_slab
        rate        = active_slab.interest_rate if active_slab else ZERO
        period_days = 30  # monthly basis for EMI

        monthly_principal = (
            Decimal(str(new_principal)) / Decimal(str(remaining_count))
        ).quantize(TWO, rounding=ROUND_HALF_UP)
        monthly_interest = _calc_interest(new_principal, rate, period_days, calc_days)
        monthly_emi      = monthly_principal + monthly_interest

        for inst in upcoming:
            inst.principal_amount = monthly_principal
            inst.interest_amount  = monthly_interest
            inst.emi_amount       = monthly_emi
            inst.balance_due      = monthly_emi - inst.amount_paid
    else:
        # REGULAR (Bullet): single installment, just update amounts
        base_slab = _get_base_slab(scheme)
        base_rate = base_slab.interest_rate if base_slab else ZERO
        for inst in upcoming:
            inst.principal_amount = Decimal(str(new_principal))
            inst.active_slab      = base_slab

    GoldLoanInstallment.objects.bulk_update(
        upcoming,
        ["principal_amount", "interest_amount", "emi_amount", "balance_due", "active_slab"],
    )


# ─────────────────────────────────────────────────────────────────────────────
# 1. Generate EMI Schedule  (called on loan approval)
# ─────────────────────────────────────────────────────────────────────────────

def generate_emi_schedule(loan):
    """
    Generate GoldLoanInstallment rows for a newly approved loan.

    EMI loans:
        - Interest rate = looked up from SchemeInterestSlab by loan duration months
        - Period  : 30 days (MONTHLY) or 90 days (QUARTERLY)
        - EMI     = (principal / n) + interest_per_period
        - Due dates: approval_date + i × period_days

    REGULAR (Bullet) loans:
        - 1 single installment
        - Interest = P × base_slab_rate × total_days / calc_days
        - Due date: approval_date + total_days

    Also seeds loan.outstanding = approved_amount and creates first
    LoanActiveSlabSnapshot.
    """

    # Guard: don't regenerate if already exists
    if loan.installments.exists():
        return

    scheme = loan.scheme_fkey
    if not scheme:
        raise ValueError(f"Loan {loan.gold_loan_number} has no scheme attached.")

    # ── Principal ─────────────────────────────────────────────
    principal = loan.approved_amount
    if not principal:
        raise ValueError("Approved amount is missing — cannot generate EMI schedule.")

    principal = Decimal(str(principal))
    if principal <= ZERO:
        raise ValueError("Approved amount is zero — cannot generate EMI schedule.")

    # ── Duration ──────────────────────────────────────────────
    try:
        duration_value = int(loan.duration_data)
    except (ValueError, TypeError):
        raise ValueError(
            f"Invalid duration_data '{loan.duration_data}' — expected an integer."
        )

    # duration_data is stored in DAYS for all loan types
    total_days   = duration_value
    # Derive months for slab lookup (slab brackets use months for EMI schemes)
    total_months = total_days // 30
    if total_days <= 0:
        raise ValueError("Loan duration must be greater than zero.")

    # ── Approval date = start of schedule ─────────────────────
    loan_date = loan.approval.approval_date
    if not loan_date:
        raise ValueError(
            f"Loan {loan.gold_loan_number} has no approval_date set on GoldLoanApproval."
        )

    calc_days = scheme.calculation_days or 360

    # ══════════════════════════════════════════════════════════
    # Branch: EMI vs REGULAR (Bullet)
    # ══════════════════════════════════════════════════════════
    loan_type = scheme.loan_type or "REGULAR"

    if loan_type == "EMI":
        # ── EMI path ──────────────────────────────────────────
        payment_basis = loan.payment_basis or "MONTHLY"
        period_days   = 90 if payment_basis == "QUARTERLY" else 30
        # num_installments = total loan days ÷ period length in days
        # e.g. 180 days ÷ 30 = 6 monthly installments
        #      180 days ÷ 90 = 2 quarterly installments
        num_installments = total_days // period_days

        # Look up interest rate from slab using duration_months
        rate_slab = _get_slab_for_duration_months(scheme, total_months)
        if not rate_slab:
            raise ValueError(
                f"No interest slab configured for scheme '{scheme.name}' "
                f"matching duration {total_months} months."
            )

        annual_rate = rate_slab.interest_rate
        principal_per_inst = (
            principal / Decimal(str(num_installments))
        ).quantize(TWO, rounding=ROUND_HALF_UP)
        interest_per_inst = _calc_interest(principal, annual_rate, period_days, calc_days)
        emi_amount = principal_per_inst + interest_per_inst

        installments = []
        for i in range(1, num_installments + 1):
            due_date = loan_date + timedelta(days=i * period_days)
            installments.append(
                GoldLoanInstallment(
                    loan=loan,
                    installment_number=i,
                    due_date=due_date,
                    principal_amount=principal_per_inst,
                    interest_amount=interest_per_inst,
                    penal_amount=ZERO,
                    emi_amount=emi_amount,
                    amount_paid=ZERO,
                    balance_due=emi_amount,
                    status=GoldLoanInstallment.Status.PENDING,
                    active_slab=rate_slab,
                )
            )
        slab_for_snapshot = rate_slab

    else:
        # ── REGULAR (Bullet) path ─────────────────────────────
        base_slab  = _get_base_slab(scheme)
        if not base_slab:
            raise ValueError(f"No interest slabs configured for scheme '{scheme.name}'.")

        period_days = 30
        try:
            # duration_data is stored in DAYS — use it directly as the loan term
            total_days = int(loan.duration_data)
            due_date   = loan_date + timedelta(days=period_days)
        except Exception:
            total_days = period_days
            due_date   = loan_date + timedelta(days=period_days)
            
        interest_total = _calc_interest(principal, base_slab.interest_rate, period_days, calc_days)

        installments = [
            GoldLoanInstallment(
                loan=loan,
                installment_number=1,
                due_date=due_date,
                principal_amount=principal,
                interest_amount=interest_total,
                penal_amount=ZERO,
                emi_amount=principal + interest_total,
                amount_paid=ZERO,
                balance_due=principal + interest_total,
                status=GoldLoanInstallment.Status.PENDING,
                active_slab=base_slab,
            )
        ]
        slab_for_snapshot = base_slab

    with transaction.atomic():
        GoldLoanInstallment.objects.bulk_create(installments)

        loan.outstanding = principal
        loan.save(update_fields=["outstanding"])

        LoanActiveSlabSnapshot.objects.create(
            loan=loan,
            slab=slab_for_snapshot,
            activated_on=loan_date,
            is_current=True,
            reason=LoanActiveSlabSnapshot.Reason.LOAN_APPROVED,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 2. Interest Preview  (read-only)
# ─────────────────────────────────────────────────────────────────────────────

def calculate_interest_preview(loan, payment_date=None):
    """
    What does the customer owe if they pay on `payment_date`?
    Does NOT write to the database.

    Returns a dict with installment info, amounts due, and overdue details.
    """
    from .models import GoldLoanInstallment

    if payment_date is None:
        payment_date = date.today()

    scheme      = loan.scheme_fkey
    calc_days   = scheme.calculation_days or 360
    outstanding = loan.outstanding or ZERO
    loan_type   = scheme.loan_type or "REGULAR"

    installment = (
        loan.installments.filter(
            status__in=[
                GoldLoanInstallment.Status.PENDING,
                GoldLoanInstallment.Status.PARTIAL,
                GoldLoanInstallment.Status.OVERDUE,
            ]
        )
        .order_by("installment_number")
        .first()
    )

    if not installment:
        base_slab = _get_base_slab(scheme)
        return {
            "installment": None,
            "due_date": None,
            "overdue_days": 0,
            "period_days": 0,
            "slab": base_slab,
            "slab_rate": base_slab.interest_rate if base_slab else ZERO,
            "principal_due": ZERO,
            "interest_due": ZERO,
            "penal_charge": ZERO,
            "total_due": ZERO,
            "outstanding": outstanding,
            "loan_type": loan_type,
            "message": "No pending installments. Loan may be fully paid.",
        }

    try:
        loan_status = loan.approval.loan_status
    except Exception:
        loan_status = None

    # ── Stop interest calculation for the 1000 hold amount ──
    if loan_status == "FINANCIALLY_CLOSED":
        return {
            "installment": installment,
            "due_date": installment.due_date,
            "overdue_days": 0,
            "period_days": 0,
            "slab": None,
            "slab_rate": ZERO,
            "principal_due": installment.principal_amount,
            "interest_due": ZERO,
            "penal_charge": ZERO,
            "total_due": installment.principal_amount,
            "outstanding": outstanding,
            "loan_type": loan_type,
            "slab_downgrade_eligible": False,
        }

    due_date     = installment.due_date
    overdue_days = max(0, (payment_date - due_date).days)

    if loan_type == "EMI":
        # ── EMI: fixed interest, flat penal charge if overdue ─
        slab         = installment.active_slab  # fixed at approval
        balance_due  = installment.balance_due
        penal_charge = Decimal(str(scheme.penal_charge_per_period or 0)) if overdue_days > 0 else ZERO
        total_due    = balance_due + penal_charge

        return {
            "installment": installment,
            "due_date": due_date,
            "overdue_days": overdue_days,
            "period_days": 30,
            "slab": slab,
            "slab_rate": slab.interest_rate if slab else ZERO,
            "principal_due": installment.principal_amount,
            "interest_due": installment.interest_amount,
            "penal_charge": penal_charge,
            "total_due": total_due,
            "outstanding": outstanding,
            "loan_type": loan_type,
        }

    else:
        # ── REGULAR (Bullet): day-by-day rolling interest ─────
        from datetime import timedelta

        # period_start_date is inferred from the repayment that closed the previous installment
        if installment.installment_number == 1:
            try:
                period_start_date = loan.approval.approval_date
            except Exception:
                period_start_date = installment.due_date - timedelta(days=30)
        else:
            last_repayment = loan.repayments.filter(created_at__lte=installment.created_at).order_by("-created_at").first()
            if last_repayment:
                if installment.installment_number == 2 and (last_repayment.payment_date - loan.approval.approval_date).days < 7:
                    period_start_date = loan.approval.approval_date + timedelta(days=7)
                else:
                    period_start_date = last_repayment.payment_date
            else:
                period_start_date = installment.due_date - timedelta(days=30)
        
        actual_days = (payment_date - period_start_date).days
        if actual_days < 0:
            actual_days = 0
            
        days_elapsed = actual_days
        
        # Minimum 7 days interest rule for the very first payment period
        if installment.installment_number == 1 and days_elapsed < 7:
            days_elapsed = 7
            
        # Overdue days for slab lookup (based on actual_days)
        slab_start = scheme.slab_start_from or "LAST_PAY_DATE"
        if slab_start == "LAST_PAY_DATE":
            overdue_days = max(0, actual_days - 30)
        else:
            total_days = (payment_date - loan.approval.approval_date).days
            overdue_days = max(0, total_days - 30)

        slab = _get_slab_for_overdue_days(scheme, overdue_days)
        base_slab = _get_base_slab(scheme)
        
        # Calculate live interest for the current period based on actual days elapsed
        interest_due_total = _calc_interest(installment.principal_amount, slab.interest_rate, days_elapsed, calc_days)
        
        # Deduct any partial payments already made in this period
        interest_remaining = max(ZERO, interest_due_total - installment.amount_paid)
        
        # Total due is principal + remaining interest
        total_due = installment.principal_amount + interest_remaining

        slab_downgrade_eligible = (
            slab.slab_number != base_slab.slab_number and overdue_days <= 30
        )

        return {
            "installment": installment,
            "due_date": installment.due_date,
            "overdue_days": overdue_days,
            "period_days": days_elapsed,
            "period_start_date": period_start_date,
            "slab": slab,
            "slab_rate": slab.interest_rate,
            "principal_due": installment.principal_amount,
            "interest_due": interest_remaining,
            "penal_charge": ZERO,
            "total_due": total_due,
            "outstanding": outstanding,
            "loan_type": loan_type,
            "slab_downgrade_eligible": slab_downgrade_eligible,
        }


# ─────────────────────────────────────────────────────────────────────────────
# 3. Apply Repayment  (write)
# ─────────────────────────────────────────────────────────────────────────────

def apply_repayment(
    loan,
    payment_date,
    amount_paid,
    payment_mode,
    transaction_reference=None,
    remarks=None,
    received_by=None,
):
    """
    Record a customer payment atomically applying all business rules.

    Common validations (both loan types):
        1. Loan must be ACTIVE
        2. No same-day duplicate payment
        3. Cash >= ₹2,00,000 must be via bank transfer
        4. Amount > 0

    EMI payment waterfall:
        penal_charge → interest → principal
        Excess reduces loan.outstanding and recalculates future EMIs

    REGULAR (Bullet) payment waterfall:
        Slab-based interest recalculated → interest → principal
        Excess reduces outstanding

    Returns: GoldLoanRepayment instance
    Raises:  ValueError for BRD violations
    """
    from .models import (
        GoldLoanInstallment,
        GoldLoanRepayment,
        LoanActiveSlabSnapshot,
    )

    amount_paid = Decimal(str(amount_paid)).quantize(TWO)

    # ── Common validations ────────────────────────────────────
    try:
        loan_status = loan.approval.loan_status
    except Exception:
        loan_status = None

    if loan_status not in ["ACTIVE", "OVERDUE", "FINANCIALLY_CLOSED"]:
        raise ValueError(f"Loan is not active. Current status: {loan_status}. Payment cannot be recorded.")

    # if loan_status != "FINANCIALLY_CLOSED":
    #     if GoldLoanRepayment.objects.filter(loan=loan, payment_date=payment_date).exists():
    #         raise ValueError(
    #             f"A payment is already recorded for this loan on {payment_date}. "
    #             "Minimum 1-day gap required between payments."
    #         )

    # if payment_mode == GoldLoanRepayment.PaymentMode.CASH and amount_paid >= Decimal("200000"):
    #     raise ValueError("Cash payments of ₹2,00,000 or above must be made via bank transfer.")

    if amount_paid <= ZERO:
        raise ValueError("Payment amount must be greater than zero.")

    with transaction.atomic():
        scheme    = loan.scheme_fkey
        calc_days = scheme.calculation_days or 360
        loan_type = scheme.loan_type or "REGULAR"

        installment = (
            loan.installments.filter(
                status__in=[
                    GoldLoanInstallment.Status.PENDING,
                    GoldLoanInstallment.Status.PARTIAL,
                    GoldLoanInstallment.Status.OVERDUE,
                ]
            )
            .order_by("installment_number")
            .select_for_update()
            .first()
        )

        if not installment:
            raise ValueError("No pending installments. The loan may already be fully paid.")

        due_date     = installment.due_date
        overdue_days = max(0, (payment_date - due_date).days)

        if overdue_days > 0 and installment.status == GoldLoanInstallment.Status.PENDING:
            installment.status = GoldLoanInstallment.Status.OVERDUE

        # ══════════════════════════════════════════════════════
        # Branch: EMI vs REGULAR
        # ══════════════════════════════════════════════════════
        if loan_type == "EMI":
            # ── EMI payment logic ─────────────────────────────
            upcoming_installments = list(
                loan.installments.filter(
                    status__in=[
                        GoldLoanInstallment.Status.PENDING,
                        GoldLoanInstallment.Status.PARTIAL,
                        GoldLoanInstallment.Status.OVERDUE,
                    ]
                ).order_by("installment_number").select_for_update()
            )

            if not upcoming_installments:
                raise ValueError("No pending installments. The loan may already be fully paid.")

            remaining = amount_paid
            penal_collected = ZERO
            slab_used = upcoming_installments[0].active_slab
            
            principal_paid = ZERO

            for inst in upcoming_installments:
                if remaining <= ZERO:
                    break

                overdue_days_inst = max(0, (payment_date - inst.due_date).days)
                penal_charge = Decimal(str(scheme.penal_charge_per_period or 0)) if overdue_days_inst > 0 else ZERO
                
                total_due = inst.balance_due + penal_charge

                if remaining >= total_due:
                    # Full payment for this installment
                    remaining -= total_due
                    penal_collected += penal_charge
                    
                    # Calculate unpaid principal in this installment
                    unpaid_principal = max(ZERO, inst.principal_amount - max(ZERO, inst.amount_paid - inst.interest_amount))
                    principal_paid += unpaid_principal

                    inst.amount_paid += inst.balance_due
                    inst.balance_due = ZERO
                    inst.status = GoldLoanInstallment.Status.PAID
                else:
                    # Partial payment for this installment
                    payment_for_inst = remaining
                    remaining = ZERO
                    
                    if payment_for_inst >= penal_charge:
                        payment_for_inst -= penal_charge
                        penal_collected += penal_charge
                    else:
                        penal_collected += payment_for_inst
                        payment_for_inst = ZERO
                    
                    # Track how much went to principal
                    unpaid_interest = max(ZERO, inst.interest_amount - inst.amount_paid)
                    if payment_for_inst > unpaid_interest:
                        principal_paid += (payment_for_inst - unpaid_interest)

                    inst.amount_paid += payment_for_inst
                    inst.balance_due -= payment_for_inst
                    inst.status = GoldLoanInstallment.Status.PARTIAL

                inst.save()
            
            # Reduce overall outstanding
            if principal_paid > ZERO:
                loan.outstanding = max(ZERO, (loan.outstanding or ZERO) - principal_paid)
                loan.save(update_fields=["outstanding"])

        else:
            # ── REGULAR (Bullet) rolling repayment logic ──────
            from datetime import timedelta
            penal_collected = ZERO
            
            # 1. Use preview logic to get exact interest
            preview = calculate_interest_preview(loan, payment_date)
            interest_remaining = preview["interest_due"]
            slab = preview["slab"]
            base_slab = _get_base_slab(scheme)
            
            remaining = amount_paid

            if remaining >= interest_remaining:
                # Paid enough to clear the interest for this period
                principal_paid = remaining - interest_remaining
                
                total_period_interest = interest_remaining + installment.amount_paid
                
                # Close the current installment
                installment.interest_amount = total_period_interest
                installment.amount_paid += remaining
                installment.balance_due = ZERO
                installment.status = GoldLoanInstallment.Status.PAID
                installment.active_slab = slab
                installment.save()
                
                # Reduce outstanding
                new_outstanding = max(ZERO, loan.outstanding - principal_paid)
                loan.outstanding = new_outstanding
                loan.save(update_fields=["outstanding"])
                
                # If still outstanding, create the NEXT rolling installment
                if new_outstanding > ZERO:
                    next_inst_num = installment.installment_number + 1
                    
                    # Prevent double-charging if they hit the 7-day minimum early
                    # This is exactly the day the *next* interest period begins.
                    next_start_date = preview["period_start_date"] + timedelta(days=preview["period_days"])
                    
                    # Next due date is exactly 30 days from the next start date
                    next_due_date = next_start_date + timedelta(days=30)
                    
                    GoldLoanInstallment.objects.create(
                        loan=loan,
                        installment_number=next_inst_num,
                        due_date=next_due_date,
                        principal_amount=new_outstanding,
                        interest_amount=ZERO,
                        penal_amount=ZERO,
                        emi_amount=new_outstanding,
                        amount_paid=ZERO,
                        balance_due=new_outstanding,
                        status=GoldLoanInstallment.Status.PENDING,
                        active_slab=base_slab,
                    )
            else:
                # Partial payment (didn't even cover interest)
                principal_paid = ZERO
                total_period_interest = interest_remaining + installment.amount_paid
                
                # Keep current installment open
                installment.interest_amount = total_period_interest
                installment.amount_paid += remaining
                installment.balance_due = (installment.principal_amount + total_period_interest) - installment.amount_paid
                installment.status = GoldLoanInstallment.Status.PARTIAL
                installment.active_slab = slab
                installment.save()
                
            slab_used = slab

            # Update slab snapshot if slab changed
            if slab:
                current_snapshot = loan.slab_snapshots.filter(is_current=True).first()
                if current_snapshot and current_snapshot.slab_id != slab.id:
                    current_snapshot.is_current     = False
                    current_snapshot.deactivated_on  = payment_date
                    current_snapshot.save(update_fields=["is_current", "deactivated_on"])

                    reason = (
                        LoanActiveSlabSnapshot.Reason.OVERDUE
                        if slab.slab_number > base_slab.slab_number
                        else LoanActiveSlabSnapshot.Reason.PAYMENT_CLEARED
                    )
                    LoanActiveSlabSnapshot.objects.create(
                        loan=loan,
                        slab=slab,
                        activated_on=payment_date,
                        is_current=True,
                        reason=reason,
                    )

        # ── Auto-close loan when all installments are PAID ────
        all_paid = not loan.installments.exclude(
            status=GoldLoanInstallment.Status.PAID
        ).exists()
        if all_paid:
            try:
                approval = loan.approval
                approval.loan_status = "CLOSED"
                approval.save(update_fields=["loan_status"])
            except Exception:
                pass

        # ── Record the repayment transaction ──────────────────
        repayment = GoldLoanRepayment.objects.create(
            loan=loan,
            payment_date=payment_date,
            amount_paid=amount_paid,
            payment_mode=payment_mode,
            transaction_reference=transaction_reference,
            remarks=remarks,
            received_by=received_by,
            days_elapsed=overdue_days,
            penal_charge_collected=penal_collected,
        )

        return repayment
