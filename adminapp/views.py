from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from drf_yasg.utils import swagger_auto_schema
from drf_yasg import openapi

from .models import (
    SchemeType, SchemeInterestSlab,
    Category, Purposeofloan, OfferType, ProductType,
    BankAccount,
)
from goldloanapp.models import LiveGoldRate
from .serializers import (
    SchemeTypeSerializer, SchemeTypeCreateSerializer, SchemeInterestSlabSerializer,
    CategorySerializer, CategoryWriteSerializer,
    PurposeOfLoanSerializer,
    OfferTypeSerializer,
    ProductTypeSerializer,
    BankAccountSerializer,
    LiveGoldRateSerializer,
)


# ─────────────────────────────────────────────────────────────────────────────
#  Helper
# ─────────────────────────────────────────────────────────────────────────────

def _ok(data, message="Success", count=None, status_code=200):
    resp = {"status": "success", "message": message, "response_code": status_code, "data": data}
    if count is not None:
        resp["count"] = count
    return Response(resp, status=status_code)


def _fail(message, details=None, status_code=400):
    resp = {"status": "failed", "message": message, "response_code": status_code}
    if details:
        resp["details"] = details
    return Response(resp, status=status_code)


# ═════════════════════════════════════════════════════════════════════════════
#  SCHEME MANAGEMENT
# ═════════════════════════════════════════════════════════════════════════════

class SchemeListCreateAPIView(APIView):
    """
    GET  /api/admin/v1/scheme/list/   — List all schemes with slabs
    POST /api/admin/v1/scheme/create/ — Create new scheme (with optional slabs)
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="List all scheme types with their interest/duration slabs.",
        manual_parameters=[
            openapi.Parameter('loan_type', openapi.IN_QUERY,
                              description="Filter by loan_type: REGULAR or EMI",
                              type=openapi.TYPE_STRING),
            openapi.Parameter('is_blocked', openapi.IN_QUERY,
                              description="Filter by blocked status: true or false",
                              type=openapi.TYPE_BOOLEAN),
        ],
        responses={200: "List of schemes"},
    )
    def get(self, request):
        try:
            qs = SchemeType.objects.prefetch_related('interest_slabs').order_by('id')
            loan_type  = request.query_params.get('loan_type')
            is_blocked = request.query_params.get('is_blocked')
            if loan_type:
                qs = qs.filter(loan_type=loan_type.upper())
            if is_blocked is not None:
                qs = qs.filter(is_blocked=(is_blocked.lower() == 'true'))
            serializer = SchemeTypeSerializer(qs, many=True)
            return _ok(serializer.data, "Schemes fetched successfully", count=qs.count())
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    @swagger_auto_schema(
        operation_description="Create a new scheme type with optional interest slabs.",
        request_body=SchemeTypeCreateSerializer,
        responses={201: SchemeTypeSerializer},
    )
    def post(self, request):
        try:
            serializer = SchemeTypeCreateSerializer(data=request.data)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            scheme = serializer.save()
            return _ok(SchemeTypeSerializer(scheme).data, "Scheme created successfully", status_code=201)
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)


class SchemeDetailAPIView(APIView):
    """
    GET    /api/admin/v1/scheme/<pk>/ — Retrieve scheme with slabs
    PATCH  /api/admin/v1/scheme/<pk>/ — Update scheme / replace slabs
    DELETE /api/admin/v1/scheme/<pk>/ — Soft-delete (set is_blocked=True)
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return SchemeType.objects.prefetch_related('interest_slabs').get(pk=pk)
        except SchemeType.DoesNotExist:
            return None

    @swagger_auto_schema(responses={200: SchemeTypeSerializer, 404: "Not found"})
    def get(self, request, pk):
        scheme = self._get(pk)
        if not scheme:
            return _fail(f"Scheme {pk} not found.", status_code=404)
        return _ok(SchemeTypeSerializer(scheme).data, "Scheme fetched successfully")

    @swagger_auto_schema(request_body=SchemeTypeCreateSerializer, responses={200: SchemeTypeSerializer})
    def patch(self, request, pk):
        try:
            scheme = self._get(pk)
            if not scheme:
                return _fail(f"Scheme {pk} not found.", status_code=404)
            serializer = SchemeTypeCreateSerializer(scheme, data=request.data, partial=True)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            scheme = serializer.save()
            return _ok(SchemeTypeSerializer(scheme).data, "Scheme updated successfully")
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    @swagger_auto_schema(
        operation_description="Soft-deletes a scheme by setting is_blocked=True.",
        responses={200: "Scheme deactivated"},
    )
    def delete(self, request, pk):
        scheme = self._get(pk)
        if not scheme:
            return _fail(f"Scheme {pk} not found.", status_code=404)
        scheme.is_blocked = True
        scheme.save(update_fields=['is_blocked'])
        return _ok({"id": pk, "is_blocked": True}, "Scheme deactivated (is_blocked=True)")


# ═════════════════════════════════════════════════════════════════════════════
#  CATEGORY
# ═════════════════════════════════════════════════════════════════════════════

class CategoryListCreateAPIView(APIView):
    """
    GET  /api/admin/v1/category/list/   — List all root categories with sub-categories
    POST /api/admin/v1/category/create/ — Create category or sub-category
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="List all active categories. Root categories include nested sub-categories.",
        manual_parameters=[
            openapi.Parameter('parent', openapi.IN_QUERY, description="Filter by parent id (0 for root only)", type=openapi.TYPE_INTEGER),
            openapi.Parameter('include_inactive', openapi.IN_QUERY, description="Include inactive records", type=openapi.TYPE_BOOLEAN),
        ],
        responses={200: "List of categories"},
    )
    def get(self, request):
        try:
            include_inactive = request.query_params.get('include_inactive', 'false').lower() == 'true'
            parent_param     = request.query_params.get('parent')

            qs = Category.objects.all().order_by('id')
            if not include_inactive:
                qs = qs.filter(is_active=True)

            if parent_param is not None:
                parent_id = int(parent_param)
                qs = qs.filter(parent_id=parent_id if parent_id > 0 else None)
            else:
                # Default: return only root categories (with sub-categories nested)
                qs = qs.filter(parent__isnull=True)

            serializer = CategorySerializer(qs, many=True)
            return _ok(serializer.data, "Categories fetched successfully", count=qs.count())
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    @swagger_auto_schema(
        operation_description="Create a new category. Set 'parent' to create a sub-category.",
        request_body=CategoryWriteSerializer,
        responses={201: CategorySerializer},
    )
    def post(self, request):
        try:
            serializer = CategoryWriteSerializer(data=request.data)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            category = serializer.save()
            return _ok(CategorySerializer(category).data, "Category created successfully", status_code=201)
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)


class CategoryDetailAPIView(APIView):
    """
    GET    /api/admin/v1/category/<pk>/ — Retrieve
    PATCH  /api/admin/v1/category/<pk>/ — Update
    DELETE /api/admin/v1/category/<pk>/ — Soft-delete
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return Category.objects.get(pk=pk)
        except Category.DoesNotExist:
            return None

    def get(self, request, pk):
        cat = self._get(pk)
        if not cat:
            return _fail(f"Category {pk} not found.", status_code=404)
        return _ok(CategorySerializer(cat).data, "Category fetched successfully")

    def patch(self, request, pk):
        try:
            cat = self._get(pk)
            if not cat:
                return _fail(f"Category {pk} not found.", status_code=404)
            serializer = CategoryWriteSerializer(cat, data=request.data, partial=True)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            cat = serializer.save()
            return _ok(CategorySerializer(cat).data, "Category updated successfully")
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    def delete(self, request, pk):
        cat = self._get(pk)
        if not cat:
            return _fail(f"Category {pk} not found.", status_code=404)
        cat.is_active = False
        cat.save(update_fields=['is_active'])
        return _ok({"id": pk, "is_active": False}, "Category deactivated")


# ═════════════════════════════════════════════════════════════════════════════
#  PURPOSE OF LOAN
# ═════════════════════════════════════════════════════════════════════════════

class PurposeOfLoanListCreateAPIView(APIView):
    """
    GET  /api/admin/v1/purpose-of-loan/list/   — List all
    POST /api/admin/v1/purpose-of-loan/create/ — Create
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        manual_parameters=[
            openapi.Parameter('include_inactive', openapi.IN_QUERY, type=openapi.TYPE_BOOLEAN),
        ],
        responses={200: "List of purposes"},
    )
    def get(self, request):
        try:
            include_inactive = request.query_params.get('include_inactive', 'false').lower() == 'true'
            qs = Purposeofloan.objects.order_by('id')
            if not include_inactive:
                qs = qs.filter(is_active=True)
            serializer = PurposeOfLoanSerializer(qs, many=True)
            return _ok(serializer.data, "Purpose of loan list fetched successfully", count=qs.count())
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    @swagger_auto_schema(request_body=PurposeOfLoanSerializer, responses={201: PurposeOfLoanSerializer})
    def post(self, request):
        try:
            serializer = PurposeOfLoanSerializer(data=request.data)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            obj = serializer.save()
            return _ok(PurposeOfLoanSerializer(obj).data, "Purpose of loan created successfully", status_code=201)
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)


class PurposeOfLoanDetailAPIView(APIView):
    """
    GET    /api/admin/v1/purpose-of-loan/<pk>/
    PATCH  /api/admin/v1/purpose-of-loan/<pk>/
    DELETE /api/admin/v1/purpose-of-loan/<pk>/
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return Purposeofloan.objects.get(pk=pk)
        except Purposeofloan.DoesNotExist:
            return None

    def get(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Purpose of loan {pk} not found.", status_code=404)
        return _ok(PurposeOfLoanSerializer(obj).data)

    def patch(self, request, pk):
        try:
            obj = self._get(pk)
            if not obj:
                return _fail(f"Purpose of loan {pk} not found.", status_code=404)
            serializer = PurposeOfLoanSerializer(obj, data=request.data, partial=True)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            obj = serializer.save()
            return _ok(PurposeOfLoanSerializer(obj).data, "Purpose of loan updated successfully")
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    def delete(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Purpose of loan {pk} not found.", status_code=404)
        obj.is_active = False
        obj.save(update_fields=['is_active'])
        return _ok({"id": pk, "is_active": False}, "Purpose of loan deactivated")


# ═════════════════════════════════════════════════════════════════════════════
#  OFFER TYPE
# ═════════════════════════════════════════════════════════════════════════════

class OfferTypeListCreateAPIView(APIView):
    """
    GET  /api/admin/v1/offer-type/list/
    POST /api/admin/v1/offer-type/create/
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            include_inactive = request.query_params.get('include_inactive', 'false').lower() == 'true'
            qs = OfferType.objects.order_by('id')
            if not include_inactive:
                qs = qs.filter(is_active=True)
            return _ok(OfferTypeSerializer(qs, many=True).data, "Offer types fetched", count=qs.count())
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    def post(self, request):
        try:
            serializer = OfferTypeSerializer(data=request.data)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            obj = serializer.save()
            return _ok(OfferTypeSerializer(obj).data, "Offer type created successfully", status_code=201)
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)


class OfferTypeDetailAPIView(APIView):
    """
    GET    /api/admin/v1/offer-type/<pk>/
    PATCH  /api/admin/v1/offer-type/<pk>/
    DELETE /api/admin/v1/offer-type/<pk>/
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return OfferType.objects.get(pk=pk)
        except OfferType.DoesNotExist:
            return None

    def get(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Offer type {pk} not found.", status_code=404)
        return _ok(OfferTypeSerializer(obj).data)

    def patch(self, request, pk):
        try:
            obj = self._get(pk)
            if not obj:
                return _fail(f"Offer type {pk} not found.", status_code=404)
            serializer = OfferTypeSerializer(obj, data=request.data, partial=True)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            return _ok(OfferTypeSerializer(serializer.save()).data, "Offer type updated successfully")
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    def delete(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Offer type {pk} not found.", status_code=404)
        obj.is_active = False
        obj.save(update_fields=['is_active'])
        return _ok({"id": pk, "is_active": False}, "Offer type deactivated")


# ═════════════════════════════════════════════════════════════════════════════
#  PRODUCT TYPE
# ═════════════════════════════════════════════════════════════════════════════

class ProductTypeListCreateAPIView(APIView):
    """
    GET  /api/admin/v1/product-type/list/
    POST /api/admin/v1/product-type/create/
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            include_inactive = request.query_params.get('include_inactive', 'false').lower() == 'true'
            qs = ProductType.objects.order_by('id')
            if not include_inactive:
                qs = qs.filter(is_active=True)
            return _ok(ProductTypeSerializer(qs, many=True).data, "Product types fetched", count=qs.count())
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    def post(self, request):
        try:
            serializer = ProductTypeSerializer(data=request.data)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            obj = serializer.save()
            return _ok(ProductTypeSerializer(obj).data, "Product type created successfully", status_code=201)
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)


class ProductTypeDetailAPIView(APIView):
    """
    GET    /api/admin/v1/product-type/<pk>/
    PATCH  /api/admin/v1/product-type/<pk>/
    DELETE /api/admin/v1/product-type/<pk>/
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return ProductType.objects.get(pk=pk)
        except ProductType.DoesNotExist:
            return None

    def get(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Product type {pk} not found.", status_code=404)
        return _ok(ProductTypeSerializer(obj).data)

    def patch(self, request, pk):
        try:
            obj = self._get(pk)
            if not obj:
                return _fail(f"Product type {pk} not found.", status_code=404)
            serializer = ProductTypeSerializer(obj, data=request.data, partial=True)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            return _ok(ProductTypeSerializer(serializer.save()).data, "Product type updated successfully")
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    def delete(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Product type {pk} not found.", status_code=404)
        obj.is_active = False
        obj.save(update_fields=['is_active'])
        return _ok({"id": pk, "is_active": False}, "Product type deactivated")


# ═════════════════════════════════════════════════════════════════════════════
#  BANK ACCOUNTS
# ═════════════════════════════════════════════════════════════════════════════

class BankAccountListCreateAPIView(APIView):
    """
    GET  /api/admin/v1/bank-accounts/        — List active bank accounts
    POST /api/admin/v1/bank-accounts/create/ — Add new bank account
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="List bank accounts for the disbursement account dropdown.",
        manual_parameters=[
            openapi.Parameter('include_inactive', openapi.IN_QUERY, type=openapi.TYPE_BOOLEAN,
                              description="Include inactive accounts (default: false)"),
        ],
        responses={200: "List of bank accounts"},
    )
    def get(self, request):
        try:
            include_inactive = request.query_params.get('include_inactive', 'false').lower() == 'true'
            qs = BankAccount.objects.order_by('bank_name', 'account_name')
            if not include_inactive:
                qs = qs.filter(is_active=True)
            return _ok(BankAccountSerializer(qs, many=True).data, "Bank accounts fetched successfully", count=qs.count())
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    @swagger_auto_schema(
        request_body=BankAccountSerializer,
        responses={201: BankAccountSerializer},
    )
    def post(self, request):
        try:
            serializer = BankAccountSerializer(data=request.data)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            obj = serializer.save()
            return _ok(BankAccountSerializer(obj).data, "Bank account created successfully", status_code=201)
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)


class BankAccountDetailAPIView(APIView):
    """
    GET    /api/admin/v1/bank-accounts/<pk>/
    PATCH  /api/admin/v1/bank-accounts/<pk>/
    DELETE /api/admin/v1/bank-accounts/<pk>/ — Soft-delete (is_active=False)
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return BankAccount.objects.get(pk=pk)
        except BankAccount.DoesNotExist:
            return None

    def get(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Bank account {pk} not found.", status_code=404)
        return _ok(BankAccountSerializer(obj).data)

    def patch(self, request, pk):
        try:
            obj = self._get(pk)
            if not obj:
                return _fail(f"Bank account {pk} not found.", status_code=404)
            serializer = BankAccountSerializer(obj, data=request.data, partial=True)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            return _ok(BankAccountSerializer(serializer.save()).data, "Bank account updated successfully")
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    def delete(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Bank account {pk} not found.", status_code=404)
        obj.is_active = False
        obj.save(update_fields=['is_active'])
        return _ok({"id": pk, "is_active": False}, "Bank account deactivated")


# ═════════════════════════════════════════════════════════════════════════════
#  LIVE GOLD RATE
# ═════════════════════════════════════════════════════════════════════════════

class LiveGoldRateListCreateAPIView(APIView):
    """
    GET  /api/admin/v1/gold-rate/list/   — List all gold rate records (history)
    POST /api/admin/v1/gold-rate/create/ — Set a new gold rate (creates a new row;
                                           the latest row is always the live rate)
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="List all gold rate entries. The last record is the currently active live rate.",
        responses={200: "List of gold rate records"},
    )
    def get(self, request):
        try:
            qs = LiveGoldRate.objects.order_by('-id')
            serializer = LiveGoldRateSerializer(qs, many=True)
            return _ok(
                serializer.data,
                "Gold rate list fetched successfully",
                count=qs.count(),
            )
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    @swagger_auto_schema(
        operation_description=(
            "Set a new live gold rate. Creates a new record. "
            "The most recently created record is always used as the live rate."
        ),
        request_body=LiveGoldRateSerializer,
        responses={201: LiveGoldRateSerializer},
    )
    def post(self, request):
        try:
            serializer = LiveGoldRateSerializer(data=request.data)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            obj = serializer.save()
            return _ok(
                LiveGoldRateSerializer(obj).data,
                "Live gold rate created successfully",
                status_code=201,
            )
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)


class LiveGoldRateDetailAPIView(APIView):
    """
    GET    /api/admin/v1/gold-rate/<pk>/ — Retrieve a specific gold rate record
    PATCH  /api/admin/v1/gold-rate/<pk>/ — Update the rate value of a record
    DELETE /api/admin/v1/gold-rate/<pk>/ — Delete a specific gold rate record
    """
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        try:
            return LiveGoldRate.objects.get(pk=pk)
        except LiveGoldRate.DoesNotExist:
            return None

    @swagger_auto_schema(
        operation_description="Retrieve a single gold rate record by ID.",
        responses={200: LiveGoldRateSerializer, 404: "Not found"},
    )
    def get(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Gold rate record {pk} not found.", status_code=404)
        return _ok(LiveGoldRateSerializer(obj).data, "Gold rate fetched successfully")

    @swagger_auto_schema(
        operation_description="Update the rate value of an existing gold rate record.",
        request_body=LiveGoldRateSerializer,
        responses={200: LiveGoldRateSerializer, 404: "Not found"},
    )
    def patch(self, request, pk):
        try:
            obj = self._get(pk)
            if not obj:
                return _fail(f"Gold rate record {pk} not found.", status_code=404)
            serializer = LiveGoldRateSerializer(obj, data=request.data, partial=True)
            if not serializer.is_valid():
                return _fail("Validation failed", serializer.errors, 400)
            return _ok(
                LiveGoldRateSerializer(serializer.save()).data,
                "Gold rate updated successfully",
            )
        except Exception as e:
            return _fail("An unexpected error occurred.", str(e), 500)

    @swagger_auto_schema(
        operation_description="Delete a specific gold rate record.",
        responses={200: "Deleted", 404: "Not found"},
    )
    def delete(self, request, pk):
        obj = self._get(pk)
        if not obj:
            return _fail(f"Gold rate record {pk} not found.", status_code=404)
        obj.delete()
        return _ok({"id": pk}, "Gold rate record deleted successfully")
