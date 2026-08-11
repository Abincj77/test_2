from rest_framework import serializers
from .models import GoldLoan, GoldLoanItem, GoldLoanItemImage, SchemeType, GoldLoanApproval, GoldLoanTest, GoldLoanCharges, TestPendingData, LiveGoldRate, GoldLoanInstallment, GoldLoanRepayment,Nominee
from django.db import transaction
from decimal import Decimal
from .utils import  format_decimal_test,validate_required_fields

class GoldLoanItemImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = GoldLoanItemImage
        fields = ['id', 'image', 'label']

class GoldLoanTestSerializer(serializers.ModelSerializer):
   
    class Meta:
        model = GoldLoanTest
        fields = "__all__"

class GoldLoanItemAndTestSerializer(serializers.ModelSerializer):
    test_detail = GoldLoanTestSerializer(source='test_item',many=True,        # ← required because test_item is a reverse FK manager
        read_only=True)

    class Meta:
        model = GoldLoanItem
        fields = [
            'id', 'loan', 'gold_type', 'test_detail'
        ]
        read_only_fields = ['net_weight']

class GoldLoanItemSerializer(serializers.ModelSerializer):
    images = serializers.SerializerMethodField(read_only=True)
    is_test_added = serializers.SerializerMethodField(read_only=True)
    nature_of_item_display = serializers.SerializerMethodField(read_only=True)
    
    class Meta:
        model = GoldLoanItem
        fields = [
            'id',
            'loan',
            'gold_type',
            'nature_of_item',
            'nature_of_item_display',
            'item_name',
            'number_of_items',
            'gross_weight',
            'stone_weight',
            'less_weight',
            'net_weight',
            'remark',
            'images',
            'is_test_added',
        ]
        read_only_fields = ['net_weight']

    def get_nature_of_item_display(self, obj):
        return obj.get_nature_of_item_display() if obj.nature_of_item else None

    def validate(self, attrs):
        """
        Validate net weight should be greater than 0
        """
 
        def get_val(key):
            val = attrs.get(key)
            if val is None and self.instance:
                val = getattr(self.instance, key, 0)
            return Decimal(str(val)) if val else Decimal("0")

        gross_weight = get_val("gross_weight")
        stone_weight = get_val("stone_weight")
        less_weight = get_val("less_weight")

        net_weight = gross_weight - stone_weight - less_weight

        if gross_weight <= 0:
            raise Exception(
                "Gross weight should be greater than 0."
            )
 
        if net_weight <= 0:
            raise Exception(
                "Net weight should be greater than 0."
            )
       
        return attrs
    
    
    def get_images(self, obj):
        images = GoldLoanItemImage.objects.filter(item__id=obj.id)
        return GoldLoanItemImageSerializer(images, many=True).data

    def get_is_test_added(self, obj):
        try:
            return GoldLoanTest.objects.filter(item=obj).exists()
        except Exception:
            return False

class GoldLoanHeaderGETSerializer(serializers.ModelSerializer):
    """
    Comprehensive GET serializer for Gold Loan header.
    Pulls status from Approval and totals from Charges.
    """

    # total_charges = serializers.ReadOnlyField(source='charges.total_charges')
    # net_disbursed_amount = serializers.ReadOnlyField(source='charges.net_disbursed_amount')
    sub_category_id = serializers.ReadOnlyField(source='sub_category_id.name')
    product_type = serializers.ReadOnlyField(source='product_type.name')


    class Meta:
        model = GoldLoan
        fields = [
            'id', 'scheme_type', 'scheme_fkey','purpose_of_loan','offer_type',
            'loan_date', 'form_number', 'active_loan_count', 'sub_category_id', 'product_type',
            'gold_loan_number', 'parent_gl_number', 'offer_reference_number',
            'payment_basis', 'duration', 'duration_data','outstanding','packet_sl_number']

class GoldLoanCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = GoldLoan
        fields = [
            'id', 'branch', 'gold_rate_per_gram', 'scheme_type', 'scheme_fkey',
            'duration_data',
            'loan_date', 'form_number', 'customer', 'customer_id','customer_code', 'active_loan_count',
            'purpose_of_loan', 'category_id', 'sub_category_id', 'product_type',
            'gold_loan_number', 'parent_gl_number', 'offer_type', 'offer_reference_number',
            'payment_basis', 'duration', 'outstanding',
        ]
        read_only_fields = ['gold_loan_number', 'gold_rate_per_gram']

    def create(self, validated_data):

        with transaction.atomic():
            # Fetch the current active gold rate (is_active=True, most recent first)
            live_gold_rate = LiveGoldRate.objects.filter(is_active=True).order_by('-created_at').first()

            if not live_gold_rate:
                raise Exception(
                    "No active gold rate is configured. "
                    "Please set an active rate from the admin panel before creating a loan."
                )

            validated_data["gold_rate_per_gram"] = live_gold_rate.rate

            loan = GoldLoan.objects.create(**validated_data)

            return loan


        
class GoldLoanApprovalSerializer(serializers.ModelSerializer):
    required_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    canvased_by = serializers.CharField(max_length=200, required=False)
    canvased_by_id = serializers.CharField(write_only=True, required=False)
    created_by = serializers.CharField(max_length=50, required=False)
    created_by_id = serializers.CharField(max_length=200, write_only=True, required=False)
    approved_by = serializers.CharField(max_length=200, required=False)
    approved_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    packet_sl_number = serializers.CharField(max_length=20, required=False, write_only=True,allow_null=True)
    is_approval = serializers.BooleanField(required=False, write_only=True, default=False)
    disbursement_account = serializers.CharField(max_length=500, required=False, allow_null=True, allow_blank=True)
    total_requested_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)

    class Meta:
        model = GoldLoanApproval
        fields = [
            'id', 'loan', 'approval_status', 'loan_status',
            'recommendation', 'remarks', 'canvassed_by_remarks',
            'required_amount', 'canvased_by', 'canvased_by_id',
            'created_by', 'created_by_id',
            'approved_by', 'approved_amount',
            'approval_date', 'payment_mode',
            'packet_sl_number','is_approval',
            'disbursement_account','total_requested_amount'
        ]

    def validate(self, attrs):
        packet_sl_number = (attrs.get("packet_sl_number") or "").strip()
        if not packet_sl_number:
            raise Exception("Required.")   
        if not packet_sl_number.isdigit():
            raise Exception("packet serial number only contains numbers")
        
        qs = GoldLoan.objects.filter(packet_sl_number__iexact=packet_sl_number)
        
        loan_obj = attrs.get("loan") or (self.instance.loan if self.instance else None)
        if loan_obj is not None:
            qs = qs.exclude(pk=loan_obj.pk)

        if qs.exists():
            raise Exception("Entered Packet serial number already exists.")

        return attrs


class GoldLoanApprovalGETSerializer(serializers.ModelSerializer):
    # From GoldLoan (via loan relationship)
    required_amount = serializers.ReadOnlyField(source='loan.required_amount')
    eligible_amount = serializers.ReadOnlyField(source='loan.eligible_amount')
    approvel_amount = serializers.ReadOnlyField(source='loan.approved_amount')

    canvased_by = serializers.ReadOnlyField(source='loan.canvased_by')
    canvased_by_id = serializers.ReadOnlyField(source='loan.canvased_by_id')
    created_by = serializers.ReadOnlyField(source='loan.created_by')
    created_by_id = serializers.ReadOnlyField(source='loan.created_by_id')
    approved_by = serializers.ReadOnlyField(source='loan.approved_by')
    appraiser_by = serializers.SerializerMethodField(read_only=True)
    packet_sl_number = serializers.SerializerMethodField(read_only=True)
    total_requested_amount = serializers.ReadOnlyField(source="loan.total_requested_amount")
    class Meta:
        model = GoldLoanApproval
        fields = [
            'loan', 'required_amount', 'eligible_amount',
            'canvased_by',
            'remarks', 'canvassed_by_remarks', 'canvased_by_id',
            'created_by', 'created_by_id',
            'approved_by', 'approvel_amount',
            'approval_status', 'loan_status',
            'approval_date', 'payment_mode',
            'appraiser_by','packet_sl_number',
            'disbursement_account','total_requested_amount'
        ]
    
    def get_packet_sl_number(self, obj):
        return obj.loan.packet_sl_number if obj.loan else None
    
    def get_appraiser_by(self, obj):
        appraiser = TestPendingData.objects.filter(loan=obj.loan).values_list('appraiser_name', flat=True).first()
        return appraiser if appraiser else None

class GoldLoanChargesSerializer(serializers.ModelSerializer):

    token_charges = serializers.ReadOnlyField(source='loan.scheme_fkey.token_charges')
    processing_fee = serializers.ReadOnlyField(source='loan.scheme_fkey.processing_fee')
    admin_charges = serializers.ReadOnlyField(source='loan.schema_fkey.admin_charges')
    doc_charge_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.doc_charge_percent')
    coll_charge_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.coll_charge_percent')
    other_charges_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.other_charges_percent')
    insurance_charges_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.insurance_charges_percent')
    appraisal_charges_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.appraisal_charges_percent')
    coll_doc_interest_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.coll_doc_interest_percent')
    coll_insure_interest_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.coll_insure_interest_percent')
    collection_interest_percent = serializers.ReadOnlyField(source='loan.scheme_fkey.collection_interest_percent')
    additional_charges = serializers.SerializerMethodField()
    class Meta:
        model = GoldLoanCharges
        fields = [
            'id', 'loan','additional_charges','total_charges', 'net_disbursed_amount',
            'token_charges','processing_fee','admin_charges',
            'doc_charge_percent',
            'coll_charge_percent',
            'other_charges_percent',
            'insurance_charges_percent',
            'appraisal_charges_percent',
            'coll_doc_interest_percent',
            'coll_insure_interest_percent',
            'collection_interest_percent',
        ]

    def get_additional_charges(self,obj):
        return format_decimal_test(obj.additional_charges)

    def create(self, validated_data):
        loan = validated_data.pop('loan')
        additional = Decimal(str(validated_data.get('additional_charges', 0) or 0))

        gold_loan_instance = GoldLoan.objects.filter(id=loan.id).select_related('scheme_fkey').first()
        if not gold_loan_instance or not gold_loan_instance.scheme_fkey:
            raise Exception("Sorry, gold loan or its scheme does not exist.")

        def to_decimal(value):
            try:
                return Decimal(str(value).strip()) if value not in (None, "", " ") else Decimal("0")
            except Exception:
                return Decimal("0")

        token      = to_decimal(gold_loan_instance.scheme_fkey.token_charges)
        processing = to_decimal(gold_loan_instance.scheme_fkey.processing_fee)
        admin      = to_decimal(gold_loan_instance.scheme_fkey.admin_charges)

        total_charges   = token + processing + admin + additional
        approved_amount = gold_loan_instance.approved_amount or Decimal("0")
        net_disbursed   = approved_amount - total_charges

        validated_data['total_charges']        = total_charges
        validated_data['net_disbursed_amount']  = net_disbursed
        validated_data['token_charges']         = token
        validated_data['processing_fee']        = processing
        validated_data['admin_charges']         = admin

        # Use update_or_create to handle OneToOne correctly
        instance, created = GoldLoanCharges.objects.update_or_create(
            loan=loan,
            defaults=validated_data
        )
        return instance
    
    def update(self, instance, validated_data):
        loan = validated_data.get('loan', instance.loan)
        
        token      = validated_data.get('token_charges', 0) or 0
        processing = validated_data.get('processing_fee', 0) or 0
        admin      = validated_data.get('admin_charges', 0) or 0
        additional = validated_data.get('additional_charges', 0) or 0

        # Calculations
        total_charges    = token + processing + admin + additional
        approved_amount  = loan.approved_amount or 0
        net_disbursed    = approved_amount - total_charges

        validated_data['total_charges']       = total_charges
        validated_data['net_disbursed_amount'] = net_disbursed

        # Use update_or_create to handle OneToOne correctly
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        return instance
        
    # def update(self,instance, validated_data):
    #     loan = validated_data.pop('loan')
    #     token      = validated_data.get('token_charges', 0) or 0
    #     processing = validated_data.get('processing_fee', 0) or 0
    #     admin      = validated_data.get('admin_charges', 0) or 0
    #     additional = validated_data.get('additional_charges', 0) or 0

    #     # Calculations
    #     total_charges    = token + processing + admin + additional
    #     approved_amount  = loan.approved_amount or 0
    #     net_disbursed    = approved_amount - total_charges

    #     validated_data['total_charges']       = total_charges
    #     validated_data['net_disbursed_amount'] = net_disbursed

    #     # Use update_or_create to handle OneToOne correctly
    #     # instance, created = GoldLoanCharges.objects.update_or_create(
    #     #     loan=loan,
    #     #     defaults=validated_data
    #     # )
    #     instance = GoldLoanCharges.objects.filter(loan=loan).first()
    #     if instance:
    #         # GoldLoanCharges.objects.update(defaults=validated_data)
    #         for attr, value in validated_data.items():
    #             setattr(instance, attr, value)
    #         instance.save()
    #     return instance



# ── Standalone Update Serializers — Not used by POST APIs ─────

class GoldLoanUpdateSerializer(serializers.ModelSerializer):
    """Serializer for partial updates to Gold Loan header fields."""
    class Meta:
        model = GoldLoan
        fields = '__all__'

class GoldLoanItemUpdateSerializer(serializers.ModelSerializer):
    """Serializer for partial updates to individual Gold Loan Items."""
    images = serializers.SerializerMethodField(read_only=True)
    is_test_added = serializers.SerializerMethodField(read_only=True)
    nature_of_item = serializers.CharField(source="get_nature_of_item_display",read_only=True)
    
    class Meta:
        model = GoldLoanItem
        fields = [
            'id',
            'loan',
            'gold_type',
            'nature_of_item',
            'item_name',
            'number_of_items',
            'gross_weight',
            'stone_weight',
            'less_weight',
            'net_weight',
            'remark',
            'images',
            'is_test_added',
        ]
        read_only_fields = ['net_weight']

    def validate(self, attrs):
        """
        Validate net weight should be greater than 0
        """
 
        def get_val(key):
            val = attrs.get(key)
            if val is None and self.instance:
                val = getattr(self.instance, key, 0)
            return Decimal(str(val)) if val else Decimal("0")

        gross_weight = get_val("gross_weight")
        stone_weight = get_val("stone_weight")
        less_weight = get_val("less_weight")

        net_weight = gross_weight - stone_weight - less_weight

        if gross_weight.as_tuple().exponent < -3:
            raise Exception("Ensure that there are no more than 3 decimal places.")
        
        if net_weight.as_tuple().exponent < -3:
            raise Exception("Ensure that there are no more than 3 decimal places.")
 
        if gross_weight <= 0:
            raise Exception(
                "gross weight must be greater than 0."
            )
 
        if net_weight <= 0:
            raise Exception(
                "Net weight must be greater than 0."
            )
       
        return attrs
    
    
    def get_images(self, obj):
        images = GoldLoanItemImage.objects.filter(item__id=obj.id)
        return GoldLoanItemImageSerializer(images, many=True).data

    def get_is_test_added(self, obj):
        try:
            return GoldLoanTest.objects.filter(item=obj).exists()
        except Exception:
            return False

class GoldLoanChargesUpdateSerializer(serializers.ModelSerializer):
    """Serializer for partial updates to Gold Loan Charges with recalculation."""
    class Meta:
        model = GoldLoanCharges
        fields = [
            'id', 'loan', 'token_charges', 'processing_fee', 'admin_charges',
            'total_charges', 'net_disbursed_amount', 'payment_mode',
            'approval_method',
        ]
        read_only_fields = ['total_charges', 'net_disbursed_amount']

    def update(self, instance, validated_data):
        loan = instance.loan
        token = validated_data.get('token_charges', instance.token_charges)
        processing = validated_data.get('processing_fee', instance.processing_fee)
        admin = validated_data.get('admin_charges', instance.admin_charges)
        
        # Recalculate totals
        total_charges = token + processing + admin
        approved_amount = loan.approved_amount or 0
        net_disbursed = approved_amount - total_charges
        
        validated_data['total_charges'] = total_charges
        validated_data['net_disbursed_amount'] = net_disbursed
        
        return super().update(instance, validated_data)


class TestPendingDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = TestPendingData
        fields = "__all__"

class GoldLoanListByCustomerIDSerializer(serializers.ModelSerializer):
    status = serializers.CharField(source='approval.loan_status', read_only=True)
    approval_status = serializers.CharField(source='approval.approval_status',read_only=True)
    class Meta:
        model = GoldLoan
        fields = [
            'id', 'scheme_type','approved_amount','approval_status',
            'gold_loan_number', 'duration', 'duration_data','outstanding','created_at', 'status']
        


class LiveGoldRateSerializer(serializers.ModelSerializer):
    class Meta:
        model    = LiveGoldRate
        ref_name = 'GoldloanLiveGoldRate'  # avoids drf-yasg ref_name clash with adminapp
        fields   = ['id', 'rate', 'effective_date', 'is_active', 'remarks', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']


# ─────────────────────────────────────────────────────────────
#  Repayment Serializers
# ─────────────────────────────────────────────────────────────

class GoldLoanInstallmentSerializer(serializers.ModelSerializer):
    """Read-only serializer for the EMI schedule table."""
    overdue_days      = serializers.IntegerField(read_only=True)
    slab_rate         = serializers.DecimalField(
        source='active_slab.interest_rate', max_digits=5, decimal_places=2, read_only=True
    )

    class Meta:
        model = GoldLoanInstallment
        fields = [
            'id', 'installment_number', 'due_date',
            'principal_amount', 'interest_amount', 'penal_amount',
            'emi_amount', 'amount_paid', 'balance_due',
            'status', 'overdue_days', 'slab_rate',
            'created_at', 'updated_at',
        ]


class GoldLoanRepaymentSerializer(serializers.ModelSerializer):
    """Read serializer for payment transaction history."""

    class Meta:
        model = GoldLoanRepayment
        fields = [
            'id', 'loan', 'payment_date', 'amount_paid', 'payment_mode',
            'transaction_reference', 'remarks', 'received_by',
            'days_elapsed',
            'created_at',
        ]
        read_only_fields = ['days_elapsed']


class RepaymentCreateSerializer(serializers.Serializer):
    """Write serializer — validates input for POST /repayment/."""
    loan            = serializers.IntegerField()
    payment_date    = serializers.DateField()
    amount_paid     = serializers.DecimalField(max_digits=12, decimal_places=2)
    payment_mode    = serializers.ChoiceField(choices=GoldLoanRepayment.PaymentMode.choices)
    transaction_reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    remarks         = serializers.CharField(required=False, allow_blank=True)
    received_by     = serializers.CharField(max_length=100, required=False, allow_blank=True)



class LoanRepaymentListSerializer(serializers.ModelSerializer):
    """
    One row per active gold loan for the Loan Repayment list page.
    Returns customer info, loan summary, and next pending EMI details.
    """
    loan_id              = serializers.IntegerField(source='id', read_only=True)
    loan_account_number  = serializers.CharField(source='gold_loan_number', read_only=True)
    customer_name        = serializers.CharField(source='customer', read_only=True)
    outstanding_balance  = serializers.DecimalField(
        source='outstanding', max_digits=12, decimal_places=2, read_only=True
    )
    loan_status          = serializers.CharField(source='approval.loan_status', read_only=True)
    approval_date        = serializers.DateField(source='approval.approval_date', read_only=True)
    next_emi_id          = serializers.SerializerMethodField()
    next_emi_number      = serializers.SerializerMethodField()
    next_emi_amount      = serializers.SerializerMethodField()
    next_emi_due_date    = serializers.SerializerMethodField()
    next_emi_status      = serializers.SerializerMethodField()
    next_emi_balance_due = serializers.SerializerMethodField()
    overdue_days         = serializers.SerializerMethodField()
    total_paid_so_far    = serializers.SerializerMethodField()

    class Meta:
        model = GoldLoan
        fields = [
            'loan_id', 'loan_account_number',
            'customer_name', 'customer_id',
            'branch',
            'approved_amount', 'outstanding_balance',
            'loan_status', 'approval_date', 'payment_basis',
            'next_emi_id', 'next_emi_number',
            'next_emi_amount', 'next_emi_due_date',
            'next_emi_status', 'next_emi_balance_due',
            'overdue_days', 'total_paid_so_far',
        ]

    def _next_installment(self, obj):
        if not hasattr(obj, '_next_inst_cache'):
            obj._next_inst_cache = (
                obj.installments.filter(
                    status__in=[
                        GoldLoanInstallment.Status.PENDING,
                        GoldLoanInstallment.Status.PARTIAL,
                        GoldLoanInstallment.Status.OVERDUE,
                    ]
                )
                .order_by('installment_number')
                .first()
            )
        return obj._next_inst_cache

    def get_next_emi_id(self, obj):
        inst = self._next_installment(obj)
        return inst.id if inst else None

    def get_next_emi_number(self, obj):
        inst = self._next_installment(obj)
        return inst.installment_number if inst else None

    def get_next_emi_amount(self, obj):
        inst = self._next_installment(obj)
        return str(inst.emi_amount) if inst else None

    def get_next_emi_due_date(self, obj):
        inst = self._next_installment(obj)
        return str(inst.due_date) if inst else None

    def get_next_emi_status(self, obj):
        inst = self._next_installment(obj)
        return inst.status if inst else None

    def get_next_emi_balance_due(self, obj):
        inst = self._next_installment(obj)
        return str(inst.balance_due) if inst else None

    def get_overdue_days(self, obj):
        inst = self._next_installment(obj)
        if not inst:
            return 0
        from django.utils import timezone
        today = timezone.now().date()
        return max(0, (today - inst.due_date).days) if today > inst.due_date else 0

    def get_total_paid_so_far(self, obj):
        from django.db.models import Sum
        total = obj.installments.aggregate(paid=Sum('amount_paid'))['paid']
        return str(total or 0)


# -----------------------------------------------------------------------------
#  SchemeType + SchemeInterestSlab Serializers
# -----------------------------------------------------------------------------
from adminapp.models import SchemeInterestSlab

class SchemeInterestSlabSerializer(serializers.ModelSerializer):
    """Serializer for a single interest/duration slab row."""
    total_rate = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)

    class Meta:
        model    = SchemeInterestSlab
        ref_name = 'GoldloanSchemeInterestSlab'
        fields = [
            'id', 'slab_number', 'from_days', 'to_days',
            'interest_rate', 'penal_rate', 'total_rate',
        ]


class SchemeTypeSerializer(serializers.ModelSerializer):
    """
    Full read serializer for SchemeType with nested slabs.
    Used for GET (list and detail) responses.
    """
    interest_slabs = SchemeInterestSlabSerializer(many=True, read_only=True)
    loan_type_display = serializers.CharField(source='get_loan_type_display', read_only=True)

    class Meta:
        model    = SchemeType
        ref_name = 'GoldloanSchemeType'
        fields = [
            'id', 'name', 'description',
            'loan_type', 'loan_type_display',
            'min_interest_amount', 'min_days',
            'min_loan_amount', 'max_loan_amount',
            'min_loan_percent', 'max_loan_percent',
            'repledge_after_days', 'slab_start_from',
            'is_blocked', 'calculation_days',
            'token_charges', 'processing_fee', 'admin_charges',
            'percentage',
            'doc_charge_percent', 'coll_charge_percent',
            'other_charges_percent', 'insurance_charges_percent',
            'appraisal_charges_percent', 'coll_doc_interest_percent',
            'coll_insure_interest_percent', 'collection_interest_percent',
            'penal_charge_per_period',
            'interest_slabs',
        ]


class SchemeTypeDetailSerializer(serializers.ModelSerializer):
    """
    Serializer specifically for SchemeTypeDetailAPIView.
    Returns ONLY:
    - duration: maps to repledge_after_days
    - payment_basis: ["BULLET"] for REGULAR, ["MONTHLY", "QUARTERLY"] for EMI
    """
    duration = serializers.IntegerField(source='repledge_after_days', read_only=True)
    payment_basis = serializers.SerializerMethodField()

    class Meta:
        model = SchemeType
        fields = ['duration', 'payment_basis']

    def get_payment_basis(self, obj):
        if obj.loan_type == SchemeType.LoanType.REGULAR:
            return ["BULLET"]
        elif obj.loan_type == SchemeType.LoanType.EMI:
            return ["MONTHLY", "QUARTERLY"]
        return []


class SchemeTypeCreateSerializer(serializers.ModelSerializer):
    """
    Write serializer for creating/updating a SchemeType.
    Accepts nested interest_slabs which are created/replaced atomically.
    """
    interest_slabs = SchemeInterestSlabSerializer(many=True, required=False)

    class Meta:
        model    = SchemeType
        ref_name = 'GoldloanSchemeTypeCreate'
        fields = [
            'id', 'name', 'description',
            'loan_type',
            'min_interest_amount', 'min_days',
            'min_loan_amount', 'max_loan_amount',
            'min_loan_percent', 'max_loan_percent',
            'repledge_after_days', 'slab_start_from',
            'is_blocked', 'calculation_days',
            'token_charges', 'processing_fee', 'admin_charges',
            'percentage',
            'doc_charge_percent', 'coll_charge_percent',
            'other_charges_percent', 'insurance_charges_percent',
            'appraisal_charges_percent', 'coll_doc_interest_percent',
            'coll_insure_interest_percent', 'collection_interest_percent',
            'penal_charge_per_period',
            'interest_slabs',
        ]
        read_only_fields = ['id']

    def create(self, validated_data):
        from django.db import transaction
        slabs_data = validated_data.pop('interest_slabs', [])
        with transaction.atomic():
            scheme = SchemeType.objects.create(**validated_data)
            for slab in slabs_data:
                SchemeInterestSlab.objects.create(scheme=scheme, **slab)
        return scheme

    def update(self, instance, validated_data):
        from django.db import transaction
        from rest_framework.exceptions import ValidationError

        slabs_data = validated_data.pop('interest_slabs', None)

        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            instance.save()

            if slabs_data is not None:
                incoming_ids = {slab['id'] for slab in slabs_data if slab.get('id')}

                slabs_to_remove = instance.interest_slabs.exclude(id__in=incoming_ids)
                protected_labels = []
                for slab in slabs_to_remove:
                    if slab.loan_snapshots.exists():
                        protected_labels.append(
                            f"Slab {slab.slab_number} "
                            f"({slab.from_days}–{slab.to_days} days @ {slab.interest_rate}%)"
                        )
                    else:
                        slab.delete()

                if protected_labels:
                    raise ValidationError(
                        {
                            "interest_slabs": (
                                "The following slab(s) cannot be removed because active loans "
                                "are still using them: "
                                + ", ".join(protected_labels)
                                + ". You may edit the slab values, but you cannot delete a slab "
                                "that is referenced by existing loans."
                            )
                        }
                    )

                for slab in slabs_data:
                    slab_id = slab.pop('id', None)
                    if slab_id:
                        SchemeInterestSlab.objects.filter(
                            id=slab_id, scheme=instance
                        ).update(**slab)
                    else:
                        SchemeInterestSlab.objects.create(scheme=instance, **slab)

        return instance





#------------------------------------------test----------------------------------------------------







class IDProofDetailsSerializer(serializers.Serializer):
    id_proof_type = serializers.ChoiceField(choices=Nominee.IDProofType.choices)
    id_proof_number = serializers.CharField()
    file_name = serializers.CharField()
    file_url = serializers.CharField()


class BankDocumentSerializer(serializers.Serializer):
    document_type = serializers.ChoiceField(choices=Nominee.BankDocumentType.choices)
    file_name = serializers.CharField()
    file_url = serializers.CharField()
    document_type_display = serializers.SerializerMethodField()

    def get_document_type_display(self, obj):
        return dict(Nominee.BankDocumentType.choices).get(
            obj.get("document_type")
        )

# class NomineeSerializer(serializers.ModelSerializer):
#     id_proofs_details = IDProofDetailsSerializer(many=True,required=False)
#     class Meta:
#         model = Nominee
#         fields = "__all__"

class NomineeSerializer(serializers.ModelSerializer):
    id_proofs_details = IDProofDetailsSerializer(many=True,required=False)
    relationship_with_borrower = serializers.CharField(required=False,allow_null=True,allow_blank=True)
    bank_documents = BankDocumentSerializer(many=True,required=False)

    class Meta:
        model = Nominee
        fields = "__all__"

    def validate(self,attrs):
        required_fields = [
            "nominee_name",
            "email",
            "relationship_with_borrower",
            "gender",
            "occupation",
            "date_of_birth",
            "mobile_number",
            "house_name",
            "road",
            "landmark",
            "pincode",
            "post_office",
            "district",
            "state",
            "country",
        ]

        validate_required_fields(attrs,required_fields)

        return attrs



# class GLBasedPlSerialzer(serializers.ModelSerializer):
#     gold_loan_number  = serializers.CharField(source='form_number', read_only=True)
#     eligible_amounts  = serializers.CharField(source='eligible_amount', read_only=True)
#     approval_dates  = serializers.CharField(source='approval.approval_date', read_only=True)
#     required_amounts  = serializers.CharField(source='required_amount', read_only=True)
#     total_requested_amounts  = serializers.CharField(source='total_requested_amount', read_only=True)
#     approved_amounts = serializers.CharField(source='approved_amount', read_only=True)
#     class Meta:
#         model = GoldLoanApproval
#         fields = ['gold_loan_number','eligible_amounts','approval_dates','required_amounts','total_requested_amounts','approved_amounts']


class GLBasedPlSerialzer(serializers.ModelSerializer):
    gold_loan_number = serializers.CharField(source="loan.gold_loan_number", read_only=True)
    eligible_amount = serializers.FloatField(source="loan.eligible_amount", read_only=True)
    approval_date = serializers.DateField(read_only=True)
    required_amount = serializers.FloatField(source="loan.required_amount", read_only=True)
    total_requested_amount = serializers.FloatField(source="loan.total_requested_amount", read_only=True)
    approved_amount = serializers.FloatField(source="loan.approved_amount", read_only=True)

    class Meta:
        model = GoldLoanApproval
        fields = [
            "gold_loan_number",
            "eligible_amount",
            "approval_date",
            "required_amount",
            "total_requested_amount",
            "approved_amount",
        ]