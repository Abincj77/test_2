from rest_framework import serializers
from .models import (
    SchemeType, SchemeInterestSlab,
    Category, Purposeofloan, OfferType, ProductType,
    BankAccount,
)


# ─────────────────────────────────────────────────────────────────────────────
#  Scheme Management
# ─────────────────────────────────────────────────────────────────────────────

class SchemeInterestSlabSerializer(serializers.ModelSerializer):
    # id must be writable so that PATCH payloads can send back existing slab IDs.
    # This allows the update() method to distinguish "update existing slab" from
    # "add new slab", keeping the same DB row (and FK references) intact.
    id       = serializers.IntegerField(allow_null=True, required=False)
    total_rate = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)

    class Meta:
        model = SchemeInterestSlab
        ref_name = 'AdminSchemeInterestSlab'
        fields = [
            'id', 'slab_number', 'from_days', 'to_days',
            'interest_rate', 'penal_rate', 'total_rate',
        ]


class SchemeTypeSerializer(serializers.ModelSerializer):
    """Full read serializer — returns scheme with nested slabs."""
    interest_slabs    = SchemeInterestSlabSerializer(many=True, read_only=True)
    loan_type_display = serializers.CharField(source='get_loan_type_display', read_only=True)

    class Meta:
        model    = SchemeType
        ref_name = 'AdminSchemeType'
        fields = [
            'id', 'name', 'description',
            'loan_type', 'loan_type_display',
            'min_interest_amount', 'min_days',
            'min_loan_amount', 'max_loan_amount',
            'min_loan_percent', 'max_loan_percent',
            'repledge_after_days', 'slab_start_from',
            'is_blocked', 'calculation_days',
            'token_charges', 'processing_fee', 'admin_charges', 'percentage',
            'doc_charge_percent', 'coll_charge_percent',
            'other_charges_percent', 'insurance_charges_percent',
            'appraisal_charges_percent', 'coll_doc_interest_percent',
            'coll_insure_interest_percent', 'collection_interest_percent',
            'penal_charge_per_period',
            'interest_slabs',
        ]


class SchemeTypeCreateSerializer(serializers.ModelSerializer):
    """Write serializer — create / update scheme with optional nested slabs."""
    interest_slabs = SchemeInterestSlabSerializer(many=True, required=False)

    class Meta:
        model    = SchemeType
        ref_name = 'AdminSchemeTypeCreate'
        fields = [
            'id', 'name', 'description',
            'loan_type',
            'min_interest_amount', 'min_days',
            'min_loan_amount', 'max_loan_amount',
            'min_loan_percent', 'max_loan_percent',
            'repledge_after_days', 'slab_start_from',
            'is_blocked', 'calculation_days',
            'token_charges', 'processing_fee', 'admin_charges', 'percentage',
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
        from django.db.models import ProtectedError
        from rest_framework.exceptions import ValidationError

        slabs_data = validated_data.pop('interest_slabs', None)

        with transaction.atomic():
            # ── 1. Update scheme-level fields ────────────────────────────
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            instance.save()

            # ── 2. Sync interest slabs (upsert + safe delete) ────────────
            if slabs_data is not None:
                # Collect IDs that the client still wants to keep
                incoming_ids = {
                    slab['id']
                    for slab in slabs_data
                    if slab.get('id')
                }

                # Slabs that are no longer in the payload → attempt deletion
                slabs_to_remove = instance.interest_slabs.exclude(id__in=incoming_ids)
                protected_labels = []
                for slab in slabs_to_remove:
                    # Check for LoanActiveSlabSnapshot references (PROTECT FK)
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

                # Upsert: update existing slabs in-place, create new ones
                for slab in slabs_data:
                    slab_id = slab.pop('id', None)
                    if slab_id:
                        SchemeInterestSlab.objects.filter(
                            id=slab_id, scheme=instance
                        ).update(**slab)
                    else:
                        SchemeInterestSlab.objects.create(scheme=instance, **slab)

        return instance


# ─────────────────────────────────────────────────────────────────────────────
#  Live Gold Rate
# ─────────────────────────────────────────────────────────────────────────────

from goldloanapp.models import LiveGoldRate


class LiveGoldRateSerializer(serializers.ModelSerializer):
    """Serializer for the live gold rate (per gram). Only one active row is used."""
    class Meta:
        model     = LiveGoldRate
        ref_name  = 'AdminLiveGoldRate'   # avoids drf-yasg ref_name clash with goldloanapp
        fields    = ['id', 'rate', 'effective_date', 'is_active', 'remarks', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']


# ─────────────────────────────────────────────────────────────────────────────
#  Category  (supports sub-categories via parent FK)
# ─────────────────────────────────────────────────────────────────────────────

class SubCategorySerializer(serializers.ModelSerializer):
    """Flat child serializer — used inside CategorySerializer."""
    class Meta:
        model  = Category
        fields = ['id', 'name', 'description', 'is_active']


class CategorySerializer(serializers.ModelSerializer):
    sub_categories = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model  = Category
        fields = ['id', 'name', 'parent', 'description', 'is_active', 'created_at', 'updated_at', 'sub_categories']
        read_only_fields = ['created_at', 'updated_at']

    def get_sub_categories(self, obj):
        children = obj.Category.filter(is_active=True)
        return SubCategorySerializer(children, many=True).data


class CategoryWriteSerializer(serializers.ModelSerializer):
    """Write serializer — no nested sub_categories."""
    class Meta:
        model  = Category
        fields = ['id', 'name', 'parent', 'description', 'is_active']


# ─────────────────────────────────────────────────────────────────────────────
#  Purpose of Loan
# ─────────────────────────────────────────────────────────────────────────────

class PurposeOfLoanSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Purposeofloan
        fields = ['id', 'name', 'description', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


# ─────────────────────────────────────────────────────────────────────────────
#  Offer Type
# ─────────────────────────────────────────────────────────────────────────────

class OfferTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model  = OfferType
        fields = ['id', 'name', 'description', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


# ─────────────────────────────────────────────────────────────────────────────
#  Product Type
# ─────────────────────────────────────────────────────────────────────────────

class ProductTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ProductType
        fields = ['id', 'name', 'description', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']


# ─────────────────────────────────────────────────────────────────────────────
#  Bank Account
# ─────────────────────────────────────────────────────────────────────────────

class BankAccountSerializer(serializers.ModelSerializer):
    account_type_display = serializers.CharField(source='get_account_type_display', read_only=True)

    class Meta:
        model  = BankAccount
        fields = [
            'id', 'account_name', 'account_number', 'bank_name',
            'branch', 'ifsc_code', 'account_type', 'account_type_display',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']
