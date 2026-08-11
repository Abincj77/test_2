from decimal import Decimal
from django.http import Http404
from django.db import transaction
from django.db.models import Sum, Q, F as models_F_expr
from django.contrib.postgres.search import TrigramWordSimilarity
from django.utils import timezone
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.conf import settings
from rest_framework import generics, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.parsers import MultiPartParser, FormParser
from .serializers import (
    GoldLoanCreateSerializer,
    GoldLoanTestSerializer,
    GoldLoanApprovalSerializer,
    GoldLoanItemImageSerializer,
    GoldLoanItemSerializer,
    GoldLoanApprovalGETSerializer,
    GoldLoanChargesSerializer,
    GoldLoanHeaderGETSerializer,
    # Standalone Update Serializers
    GoldLoanUpdateSerializer,
    GoldLoanItemUpdateSerializer,
    GoldLoanChargesUpdateSerializer,
    TestPendingDataSerializer,
    GoldLoanItemAndTestSerializer,
    GoldLoanListByCustomerIDSerializer,
    LiveGoldRateSerializer,
    GoldLoanInstallmentSerializer,
    GoldLoanRepaymentSerializer,
    RepaymentCreateSerializer,
    LoanRepaymentListSerializer,NomineeSerializer,GLBasedPlSerialzer
)
from .models import (
    GoldLoan,
    GoldLoanItem,
    SchemeType,
    GoldLoanItemImage,
    GoldLoanTest,
    GoldLoanApproval,
    GoldLoanCharges,
    Category,
    Purposeofloan,
    OfferType,
    ProductType,
    TestPendingData,
    LiveGoldRate,
    GoldLoanInstallment,
    GoldLoanRepayment,Nominee, GoldLoanClosure
)

from drf_yasg.utils import swagger_auto_schema
from drf_yasg import openapi
from goldloan.general.general_function import send_sms, get_user_permissions, fetch_customer_id_by_code
from .utils import upload_file, delete_file,format_decimal_test
from . import repayment_engine
import random
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import NotFound


# ── Eligible Amount Helper ─────────────────────────────────────────────────────
def calculate_eligible_amount(loan):
    """
    Recalculate the eligible_amount for a GoldLoan based on the RBI LTV tiers
    defined in settings.GOLD_LOAN_LTV_TIERS.

    Formula:
        total_gold_value = sum(item.net_weight) * loan.gold_rate_per_gram
        LTV% = resolved from settings.GOLD_LOAN_LTV_TIERS based on gold value
        max_ltv = total_gold_value * LTV%
        eligible_amount = max_ltv / (1 + interest_factor)
            where interest_factor = (highest_rate/100) * (duration_days / calc_days)

    Saves the result to loan.eligible_amount and returns the value.
    Returns None if required inputs (scheme / gold_rate) are missing.
    """
    try:
        from decimal import Decimal
        from django.conf import settings as django_settings

        scheme = loan.scheme_fkey
        rate   = loan.gold_rate_per_gram

        if not (scheme and rate):
            return None

        total_net_weight = (
            loan.items.aggregate(total=Sum("net_weight"))["total"]
            or Decimal("0.000")
        )

        total_price = total_price = total_net_weight * Decimal(str(rate))

        # ── Resolve LTV% from settings.GOLD_LOAN_LTV_TIERS ───────────────────
        # Tiers are checked top-to-bottom; first matching tier wins.
        # A tier with max_value=None is the catch-all (must be last).
        ltv_tiers = getattr(django_settings, "GOLD_LOAN_LTV_TIERS", [
            {"max_value": 250000, "ltv_pct": 85},
            {"max_value": 500000, "ltv_pct": 80},
            {"max_value": None,   "ltv_pct": 75},
        ])
        percentage_val = Decimal("75")  # safe fallback
        for tier in ltv_tiers:
            if tier["max_value"] is None or total_price <= Decimal(str(tier["max_value"])):
                percentage_val = Decimal(str(tier["ltv_pct"]))
                break
        # ─────────────────────────────────────────────────────────────────────

        max_ltv = total_price * percentage_val / Decimal("100")

        highest_slab = scheme.interest_slabs.order_by("-interest_rate").first()
        highest_rate = highest_slab.interest_rate if highest_slab else Decimal("0")

        duration_val  = int(loan.duration_data) if loan.duration_data else 0
        total_months  = duration_val * 12 if loan.duration == "YEARS" else duration_val
        duration_days = total_months * 30
        calc_days     = Decimal(str(scheme.calculation_days or 360))

        if highest_rate > 0 and duration_days > 0:
            interest_factor = (
                (highest_rate / Decimal("100"))
                * (Decimal(str(duration_days)) / calc_days)
            )
            eligible = (max_ltv / (Decimal("1") + interest_factor)).quantize(
                Decimal("0.01")
            )
        else:
            eligible = max_ltv.quantize(Decimal("0.01"))

        loan.eligible_amount = eligible
        loan.save(update_fields=["eligible_amount"])
        return eligible

    except Exception:
        return None
# ──────────────────────────────────────────────────────────────────────────────


class FileUploadAPIView(APIView):
    """
    Reusable file upload endpoint.
    Saves the file to the media folder and returns the stored relative path.
    Use this endpoint first, then pass the returned 'file_path' to any other API
    (e.g. GoldLoanItemImage, customer_photo, etc.).
    """

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @swagger_auto_schema(
        operation_description=(
            "Upload a file (image or PDF) to the server media folder. "
            "Returns the relative file path to store in the database. "
            "Supported types: jpg, jpeg, png, webp, gif, pdf. "
            "Max size: 10 MB for images, 20 MB for PDFs."
        ),
        manual_parameters=[
            openapi.Parameter(
                "file",
                openapi.IN_FORM,
                description="The file to upload (image or PDF).",
                type=openapi.TYPE_FILE,
                required=True,
            ),
            openapi.Parameter(
                "subfolder",
                openapi.IN_FORM,
                description=(
                    "Subfolder inside media/ to store the file. "
                    "Examples: 'gold_loan/items', 'gold_loan/customer_photos'. "
                    "Defaults to 'uploads'."
                ),
                type=openapi.TYPE_STRING,
                required=False,
            ),
        ],
        responses={
            201: openapi.Response(
                description="File uploaded successfully",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "File uploaded successfully",
                        "response_code": 201,
                        "data": {
                            "file_path": "gold_loan/items/3f8a2c91e4b04f7d9a6b1234.jpg",
                            "file_url": "https://your-domain.com/media/gold_loan/items/3f8a2c91e4b04f7d9a6b1234.jpg",
                            "original_name": "ring_photo.jpg",
                            "file_size_kb": 245.3,
                            "content_type": "image/jpeg",
                        },
                    }
                },
            ),
            400: openapi.Response(
                description="Validation error — missing file, wrong type, or size exceeded",
                examples={
                    "application/json": {
                        "status": "failed",
                        "message": "File type 'video/mp4' is not allowed. Accepted types: .gif, .jpg, .jpeg, .pdf, .png, .webp",
                        "response_code": 400,
                    }
                },
            ),
        },
    )
    def post(self, request, *args, **kwargs):
        file = request.FILES.get("file")

        # ── Validate file is present ───────────────────────────────────────────
        if not file:
            return Response(
                {
                    "status": "failed",
                    "message": "No file provided. Send the file with the key 'file' as multipart/form-data.",
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Read optional subfolder (sanitise to avoid path traversal) ─────────
        subfolder = request.data.get("subfolder", "uploads").strip().strip("/")
        if not subfolder:
            subfolder = "uploads"

        # ── Call the utility ───────────────────────────────────────────────────
        try:
            relative_path = upload_file(file, subfolder=subfolder)
        except ValidationError as exc:
            message = exc.message if hasattr(exc, "message") else str(exc)
            return Response(
                {
                    "status": "failed",
                    "message": message,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Build file_url for response ───────────────────────────────────────
        # S3 mode  → upload_file() already returns the full S3 URL
        # Local mode → upload_file() returns relative path, build full URL here
        is_local = getattr(settings, "IS_LOCAL", True)
        if is_local:
            file_url = f"{request.scheme}://{request.get_host()}/media/{relative_path}"
        else:
            file_url = relative_path  # already a full S3 URL

        return Response(
            {
                "status": "success",
                "message": "File uploaded successfully",
                "response_code": status.HTTP_201_CREATED,
                "data": {
                    "file_path": relative_path,          # ← store this in DB
                    "file_url": file_url,                # ← use this to display
                    "original_name": file.name,
                    "file_size_kb": round(file.size / 1024, 2),
                    "content_type": file.content_type,
                    "storage": "local" if is_local else "s3",
                },
            },
            status=status.HTTP_201_CREATED,
        )


class GoldLoanCreateAPIView(generics.CreateAPIView):
    """
    API view to create a new Gold Loan with nested items and images.
    """

    queryset = GoldLoan.objects.all()
    serializer_class = GoldLoanCreateSerializer
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Create a new Gold Loan (metadata/header only). Items should be added separately using the dedicated Item Creation API.",
        request_body=GoldLoanCreateSerializer,
        responses={
            201: openapi.Response(
                description="Gold Loan created successfully",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan created successfully",
                        "response_code": 201,
                        "data": {},
                    }
                },
            ),
            400: "Validation failed",
        },
    )
    def create(self, request, *args, **kwargs):
        try:
            serializer = self.get_serializer(data=request.data)
            if serializer.is_valid():
                self.perform_create(serializer)
                return Response(
                    {
                        "status": "success",
                        "message": "Gold Loan created successfully",
                        "response_code": status.HTTP_201_CREATED,
                        "data": serializer.data,
                    },
                    status=status.HTTP_201_CREATED,
                )

            return Response(
                {
                    "status": "failed",
                    "message": "Validation failed",
                    "details": serializer.errors,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred during Gold Loan creation.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class GoldLoanDropdownsAPIView(APIView):
    """
    Single GET API to list dropdown values based on a 'section' query parameter.
    Valid sections: loan-info, item-info, test-info, approval-info, charges-info.
    """

    permission_classes = [AllowAny]

    @swagger_auto_schema(
        operation_description="Get dropdown choices for various sections of the Gold Loan module.",
        manual_parameters=[
            openapi.Parameter(
                "customer_id",
                openapi.IN_QUERY,
                description="Customer ID to fetch choices for.",
                type=openapi.TYPE_STRING,
                required=False,
            ),
            openapi.Parameter(
                "section",
                openapi.IN_QUERY,
                description="Section name to fetch choices for.",
                type=openapi.TYPE_STRING,
                required=True,
                enum=[
                    "loan-info",
                    "item-info",
                    "test-info",
                    "approval-info",
                    "charges-info",
                    "outstanding_amount",
                    "nominee-info"
                ],
            ),
        ],
        responses={
            200: openapi.Response(
                description="Success - returns dropdown choices",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Choices for loan-info",
                        "response_code": 200,
                        "data": {},
                    }
                },
            ),
            400: "Invalid section",
        },
    )
    def get(self, request, *args, **kwargs):
        try:
            section = request.query_params.get("section", "").strip().lower()
            customer_id = request.query_params.get("customer_id", "").strip()
            active_loans_qs = GoldLoan.objects.filter(
                customer_id=customer_id, approval__loan_status="ACTIVE",approval__approval_status="APPROVED"
            )
            active_loan_count = active_loans_qs.count()

            outstanding_amount = active_loans_qs.aggregate(
                total_amount=Sum("outstanding")
            )["total_amount"]

            section_map = {
                "loan-info": lambda: self._get_loan_info(customer_id),
                "item-info": self._get_item_info,
                "test-info": self._get_test_info,
                "charges-info": self._get_charges_info,
                "approval-info": self._get_approval_info,
                "outstanding_amount":outstanding_amount,
                "nominee-info": self._get_nominee_info
            }

            if not section:
                return Response(
                    {
                        "status": "failed",
                        "message": f"Please provide a section. Valid options: {', '.join(section_map.keys())}",
                        "response_code": status.HTTP_400_BAD_REQUEST,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            handler = section_map.get(section)
            if not handler:
                return Response(
                    {
                        "status": "failed",
                        "message": f"Invalid section '{section}'. Valid options: {', '.join(section_map.keys())}",
                        "response_code": status.HTTP_400_BAD_REQUEST,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            return Response(
                {
                    "status": "success",
                    "message": f"Dropdown values for {section} fetched successfully",
                    "response_code": status.HTTP_200_OK,
                    "data": handler(),
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred while fetching dropdowns.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    def _get_approval_info(self):
        return {
            "approval_statuses": [
                {"value": c[0], "label": c[1]} for c in GoldLoanApproval.ApprovalStatus.choices
            ],
            "loan_statuses": [
                {"value": c[0], "label": c[1]} for c in GoldLoanApproval.LoanStatus.choices
            ],
        }
    def _get_loan_info(self, customer_id):
        active_loans_qs = GoldLoan.objects.filter(
                customer_id=customer_id, approval__loan_status=GoldLoanApproval.LoanStatus.ACTIVE,approval__approval_status=GoldLoanApproval.ApprovalStatus.APPROVED
            )
        active_count = active_loans_qs.count()

        outstanding_amount = active_loans_qs.aggregate(
                total_amount=Sum("outstanding")
            )["total_amount"]

        # Fetch the current active gold rate
        live_rate_obj = LiveGoldRate.objects.filter(is_active=True).order_by('-created_at').first()
        live_gold_rate = {
            "id": live_rate_obj.id,
            "rate": live_rate_obj.rate,
            "effective_date": str(live_rate_obj.effective_date) if live_rate_obj.effective_date else None,
        } if live_rate_obj else None

        return {
            "live_gold_rate": live_gold_rate,
            "scheme_types": [
                {
                    "id": s.id,
                    "name": s.name,
                    "description": s.description,
                    "token_charges": s.token_charges,
                    "processing_fee": s.processing_fee,
                    "admin_charges": s.admin_charges,
                    "percentage": s.percentage,
                    "doc_charge_percent": s.doc_charge_percent,
                    "coll_charge_percent": s.coll_charge_percent,
                    "other_charges_percent": s.other_charges_percent,
                    "insurance_charges_percent": s.insurance_charges_percent,
                    "appraisal_charges_percent": s.appraisal_charges_percent,
                    "coll_doc_interest_percent": s.coll_doc_interest_percent,
                    "coll_insure_interest_percent": s.coll_insure_interest_percent,
                    "collection_interest_percent": s.collection_interest_percent,
                }
                for s in SchemeType.objects.filter(is_blocked=False)
            ],
            "sub_categories": [
                {
                    "id": c.id,
                    "name": c.name,
                    "description": c.description,
                    "parent_id": c.parent_id,
                }
                for c in Category.objects.filter(parent__isnull=False)
            ],
            "product_types": [
                {"value": p.id, "label": p.name} for p in ProductType.objects.all()
            ],
            "offer_types": [
                {"id": c.id, "name": c.name, "description": c.description}
                for c in OfferType.objects.all()
            ],
            "payment_basis": [
                {"value": c[0], "label": c[1]} for c in GoldLoan.PaymentBasis.choices
            ],
            "approval_statuses": [
                {"value": c[0], "label": c[1]} for c in GoldLoan.ApprovalStatus.choices
            ],
            "active_loan_count": [
                {"count": active_count}
            ],
            "purpose_of_loan": [{"name": p.name} for p in Purposeofloan.objects.all()],
            "outstanding_amount": outstanding_amount
        }


    def _get_item_info(self):
        return {
            "gold_types": [
                {"value": c[0], "label": c[1]} for c in GoldLoanItem.GoldType.choices
            ],
            "nature_of_items": [
                {"value": c[0], "label": c[1]}
                for c in GoldLoanItem.NatureOfItem.choices
            ],
            "payment_modes": [
                {"value": c[0], "label": c[1]} for c in GoldLoanApproval.PaymentMode.choices
            ],
        }

    def _get_test_info(self):
        return {
            "test_results": [],  # Removed test_result from model
        }

    def _get_charges_info(self):
        return {
            "payment_modes": [
                {"value": c[0], "label": c[1]}
                for c in GoldLoanCharges.PaymentMode.choices
            ],
            "approval_methods": [
                {"value": c[0], "label": c[1]}
                for c in GoldLoanCharges.ApprovalMethod.choices
            ],
        }
    
    def _get_nominee_info(self):
        return {
            "relationship_with_borrower": [
                {"value": c[0], "label": c[1]} for c in Nominee.RelationShipWithBorrowe.choices
            ],
            "gender": [
                {"value": c[0], "label": c[1]}
                for c in Nominee.Gender.choices
            ],
            "id_proof_type": [
                {"value": c[0], "label": c[1]} for c in Nominee.IDProofType.choices
            ],
        }


class GoldLoanApprovalDetailAPIView(APIView):
    """
    API view to get comprehensive Gold Loan Approval and Financial details.
    """

    # permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Get all data for the Approval tab, including loan amounts, appraiser name, and status.",
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan to fetch approval details for.",
                type=openapi.TYPE_INTEGER,
                required=True,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Approval details fetched successfully",
                        "data": {
                            "loan": 1,
                            "required_amount": "50000.00",
                            "eligible_amount": "45000.00",
                            "approved_amount": "45000.00",
                            "appraiser_name": "John Doe",
                            "approved_by": "Staff A",
                            "canvased_by": "Agent B",
                            "net_amount": "44500.00",
                            "instr_number": "TXN123",
                            "approval_status": "APPROVED",
                            "loan_status": "ACTIVE",
                            "recommendation": "Pass",
                            "remarks": "Verified",
                            "response_code": 200,
                        },
                    }
                },
            ),
            404: "Loan not found",
        },
    )
    def get(self, request, *args, **kwargs):
        loan_id = kwargs.get("loan_id")
        try:
            loan = GoldLoan.objects.get(id=loan_id)
            # Ensure an approval record exists to serialize
            approval_instance, created = GoldLoanApproval.objects.get_or_create(
                loan=loan,
                defaults={
                    "loan_status": GoldLoanApproval.LoanStatus.PENDING,
                    "approval_status": GoldLoanApproval.ApprovalStatus.PENDING,
                },
            )

            serializer = GoldLoanApprovalGETSerializer(approval_instance)
            return Response(
                {
                    "status": "success",
                    "message": "Approval details fetched successfully",
                    "response_code": status.HTTP_200_OK,
                    "data": serializer.data,
                },
                status=status.HTTP_200_OK,
            )

        except GoldLoan.DoesNotExist:
            return Response(
                {
                    "status": "failed",
                    "message": f"Gold Loan with ID '{loan_id}' not found.",
                    "response_code": status.HTTP_404_NOT_FOUND,
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred while fetching approval details.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# class GoldLoanTestCreateAPIView(generics.CreateAPIView):
#     """
#     API view to create a new Gold Loan Test and initialize Approval.
#     """

#     queryset = GoldLoanTest.objects.all()
#     serializer_class = GoldLoanTestSerializer
#     permission_classes = [IsAuthenticated]

#     @swagger_auto_schema(
#         operation_description="Create a new Gold Loan Test and initialize Approval record with PENDING status.",
#         request_body=GoldLoanTestSerializer,
#         responses={
#             201: openapi.Response(
#                 description="Success - Gold Loan Test created and Approval initialized",
#                 examples={
#                     "application/json": {
#                         "status": "success",
#                         "message": "Gold Loan Test created and Approval initialized",
#                         "response_code": 201,
#                         "data": {},
#                     }
#                 },
#             ),
#             400: "Validation failed",
#         },
#     )
#     def create(self, request, *args, **kwargs):
#         try:
#             serializer = self.get_serializer(data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     test_instance = serializer.save()
#                     loan = test_instance.loan

#                     # Create or Update Approval record with PENDING status
#                     GoldLoanApproval.objects.update_or_create(
#                         loan=loan,
#                         defaults={
#                             "approval_status": GoldLoanApproval.ApprovalStatus.PENDING,
#                             "loan_status": GoldLoanApproval.LoanStatus.PENDING,
#                         },
#                     )

#                 return Response(
#                     {
#                         "status": "success",
#                         "message": "Gold Loan Test created and Approval initialized",
#                         "response_code": status.HTTP_201_CREATED,
#                         "data": serializer.data,
#                     },
#                     status=status.HTTP_201_CREATED,
#                 )

#             return Response(
#                 {
#                     "status": "failed",
#                     "message": "Validation failed",
#                     "details": serializer.errors,
#                     "response_code": status.HTTP_400_BAD_REQUEST,
#                 },
#                 status=status.HTTP_400_BAD_REQUEST,
#             )
#         except Exception as e:
#             return Response(
#                 {
#                     "status": "failed",
#                     "message": "An unexpected error occurred during Gold Loan Test creation.",
#                     "details": str(e),
#                     "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
#                 },
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             )

class GoldLoanTestAPIView(generics.GenericAPIView):
    serializer_class = GoldLoanTestSerializer
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Create or Update Gold Loan Test by item ID.",
        request_body=GoldLoanTestSerializer,
        responses={200: GoldLoanTestSerializer, 400: "Validation Error"},
    )
    def post(self, request):
        try:
            item_id = request.data.get("item")
            instance = GoldLoanTest.objects.filter(item_id=item_id).first()
            serializer = self.get_serializer(instance, data=request.data, partial=bool(instance))

            if not serializer.is_valid():
                return Response({"status": "failed", "details": serializer.errors}, status=400)

            with transaction.atomic():
                test = serializer.save(item_id=item_id)
                GoldLoanApproval.objects.update_or_create(
                    loan=test.loan,
                    # defaults={"approval_status": GoldLoanApproval.ApprovalStatus.PENDING},
                )

            msg = "Updated" if instance else "Created"
            return Response({"status": "success", "message": f"Gold Loan Test {msg}", "data": serializer.data}, status=200)

        except Exception as e:
            return Response({"status": "failed", "message": str(e)}, status=500)

class GoldLoanApprovalPostAPIView(generics.GenericAPIView):
    queryset = GoldLoanApproval.objects.all()
    serializer_class = GoldLoanApprovalSerializer
    # permission_classes = [IsAuthenticated]
    http_method_names = ["post"]

    @swagger_auto_schema(
        operation_description=(
            "Create or update gold loan approval. "
            "Send is_approval=true when the request is for approval permission checking."
        ),
        request_body=GoldLoanApprovalSerializer,
        responses={
            201: openapi.Response(
                description="Gold Loan Approval created successfully",
                schema=GoldLoanApprovalSerializer,
            ),
            200: openapi.Response(
                description="Gold Loan Approval updated successfully",
                schema=GoldLoanApprovalSerializer,
            ),
            400: openapi.Response(
                description="Validation failed"
            ),
            403: openapi.Response(
                description="Access denied. Checker permission required."
            ),
            500: openapi.Response(
                description="Unexpected error"
            ),
        },
    )

    def post(self, request, *args, **kwargs):
        try:
            loan_id = request.data.get("loan")
            user_id = request.auth.get("user_id") if request.auth else None
            
            # ── Extract raw token string from Authorization header ─────────
            auth_header = request.META.get("HTTP_AUTHORIZATION", "")
            access_token_str = auth_header.split(" ")[-1] if auth_header else None
            
            # Coerce is_approval to a real Python bool.
            # Form-data sends booleans as strings ("false", "true"),
            # so a plain truthiness check on the raw value is wrong.
            _raw_is_approval = request.data.get('is_approval', False)
            if isinstance(_raw_is_approval, str):
                is_approval = _raw_is_approval.strip().lower() in ('true', '1', 'yes')
            else:
                is_approval = bool(_raw_is_approval)
            if is_approval:
                # ── Permission check (with auto fallback on expiry) ────────────
                user_check = get_user_permissions(access_token_str, user_id)
                if not user_check:
                    return Response(
                        {
                            "status": "failed",
                            "message": "Access denied. Checker permission required.",
                            "response_code": status.HTTP_403_FORBIDDEN,
                        },
                        status=status.HTTP_403_FORBIDDEN,
                    )
            
            payment_mode = request.data.get('payment_mode',None)
            if payment_mode:
                allowed_payment_modes = [choice[0] for choice in GoldLoanApproval.PaymentMode.choices]
                if payment_mode not in allowed_payment_modes:
                    raise Exception(f"Invalid payment mode. Allowed values are: {', '.join(allowed_payment_modes)}")

            existing = GoldLoanApproval.objects.filter(loan_id=loan_id).first()  # Select related loan for efficiency
            partial = existing is not None
            mutable_data = request.data.copy()
            aproved_by      = mutable_data.pop("approved_by", None)
            approvel_amount = mutable_data.pop("approved_amount", None)

            # QueryDict.pop() returns a list in multipart/form-data requests.
            # Safely extract the scalar value.
            if isinstance(aproved_by, list):
                aproved_by = aproved_by[0] if aproved_by else None
            if isinstance(approvel_amount, list):
                approvel_amount = approvel_amount[0] if approvel_amount else None
            # ✅ Pass instance=existing so DRF excludes it from unique validation
            serializer = self.get_serializer(
                instance=existing,
                data=request.data,
                partial=partial
            )

            if not serializer.is_valid():
                return Response(
                    {
                        "status": "failed",
                        "message": "Validation failed",
                        "details": serializer.errors,
                        "response_code": status.HTTP_400_BAD_REQUEST,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            validated = serializer.validated_data
            loan = validated.get("loan")

            # Build defaults only from fields actually sent
            defaults = {
                k: validated[k] for k in ["recommendation", "remarks", "approval_date", "canvassed_by_remarks", "payment_mode", "disbursement_account"] if k in validated
            }

            # Only staff can update status fields
            defaults.update(
                {
                    k: validated[k]
                    for k in ["approval_status", "loan_status"]
                    if k in validated
                }
            )

            # Update GoldLoan fields if provided
            if any(f in validated for f in ["required_amount", "canvased_by", "created_by_id", "created_by", "packet_sl_number","total_requested_amount"]):
                for field in ["required_amount", "canvased_by", "canvased_by_id", "created_by", "created_by_id", "packet_sl_number","total_requested_amount"]:
                    if field in validated:
                        setattr(loan, field, validated[field])
                if approvel_amount is not None:
                    loan.approved_amount = approvel_amount # Update approved_amount if provided
                    loan.outstanding = approvel_amount
                if aproved_by is not None:
                    loan.approved_by = aproved_by  # Update approved_by if provided
                loan.approved_by_id = user_id  # Set approved_by_id from token
                # ── Auto-calculate eligible_amount when required_amount is given ──

                loan.save()

            # Update GoldLoanApproval
            instance, created = GoldLoanApproval.objects.update_or_create(
                loan=loan, defaults=defaults
            )

            # ── Persist disbursement_account to GoldLoanApproval (BANK mode) ──
            disbursement_account = validated.get("disbursement_account")
            if disbursement_account is not None:
                instance.disbursement_account = disbursement_account
                instance.save(update_fields=["disbursement_account"])

            # ── Auto-generate GL number on first APPROVAL ─────────────────
            if defaults.get("approval_status") == GoldLoanApproval.ApprovalStatus.APPROVED:
                try:
                    if not loan.gold_loan_number:
                        loan.gold_loan_number = GoldLoan.generate_loan_number()
                        loan.save(update_fields=["gold_loan_number"])
                except Exception as num_err:
                    import logging
                    logging.getLogger(__name__).warning(
                        f"Loan number generation failed for loan ID {loan.id}: {num_err}"
                    )

                # ── Auto-generate EMI schedule when loan is APPROVED ───────
                try:
                    repayment_engine.generate_emi_schedule(loan)
                except Exception as emi_err:
                    # Log but don't fail the approval — schedule can be regenerated
                    import logging
                    logging.getLogger(__name__).warning(
                        f"EMI schedule generation failed for loan {loan.gold_loan_number}: {emi_err}"
                    )


            return Response(
                {
                    "status": "success",
                    "message": (
                        "Gold Loan Approval created successfully"
                        if created
                        else "Gold Loan Approval updated successfully"
                    ),
                    "response_code": (
                        status.HTTP_201_CREATED if created else status.HTTP_200_OK
                    ),
                    "eligible_amount": str(loan.eligible_amount) if loan.eligible_amount else None,
                    "total_requested_amount": str(loan.total_requested_amount) if loan.total_requested_amount else None,
                    "packet_sl_number": loan.packet_sl_number,
                    "data": self.get_serializer(instance, partial=True).data,
                },
                status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
            )

        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

# class GoldLoanApprovalPostAPIView(generics.GenericAPIView):
#     queryset = GoldLoanApproval.objects.all()
#     serializer_class = GoldLoanApprovalSerializer
#     permission_classes = [IsAuthenticated]
#     http_method_names = ["post"]

#     def post(self, request, *args, **kwargs):
#         try:
#             loan_id = request.data.get("loan")

#             # Detect create or update based on loan_id existence in DB
#             existing = GoldLoanApproval.objects.filter(loan_id=loan_id).first()
#             partial = existing is not None

#             serializer = self.get_serializer(data=request.data, partial=partial)

#             if not serializer.is_valid():
#                 return Response(
#                     {
#                         "status": "failed",
#                         "message": "Validation failed",
#                         "details": serializer.errors,
#                         "response_code": status.HTTP_400_BAD_REQUEST,
#                     },
#                     status=status.HTTP_400_BAD_REQUEST,
#                 )

#             validated = serializer.validated_data
#             loan = validated.get("loan")

#             # Build defaults only from fields actually sent
#             defaults = {
#                 k: validated[k] for k in ["recommendation", "remarks"] if k in validated
#             }

#             # Only staff can update status fields
#             if request.user.is_staff:
#                 defaults.update(
#                     {
#                         k: validated[k]
#                         for k in ["approval_status", "loan_status"]
#                         if k in validated
#                     }
#                 )

#             # Update GoldLoan fields if provided
#             if any(f in validated for f in ["required_amount", "canvased_by","created_by_id","created_by"]):
#                 for field in ["required_amount", "canvased_by", "canvased_by_id", "created_by", "created_by_id"]:
#                     if field in validated:
#                         setattr(loan, field, validated[field])
#                 loan.save()

#             # Upsert GoldLoanApproval
#             instance, created = GoldLoanApproval.objects.update_or_create(
#                 loan=loan, defaults=defaults
#             )

#             return Response(
#                 {
#                     "status": "success",
#                     "message": (
#                         "Gold Loan Approval created successfully"
#                         if created
#                         else "Gold Loan Approval updated successfully"
#                     ),
#                     "response_code": (
#                         status.HTTP_201_CREATED if created else status.HTTP_200_OK
#                     ),
#                     "data": self.get_serializer(instance, partial=True).data,
#                 },
#                 status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
#             )

#         except Exception as e:
#             return Response(
#                 {
#                     "status": "failed",
#                     "message": "An unexpected error occurred.",
#                     "details": str(e),
#                     "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
#                 },
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             )


# class GoldLoanApprovalPostAPIView(generics.CreateAPIView):
#     """
#     API view to create or update Gold Loan Approval.
#     """

#     queryset = GoldLoanApproval.objects.all()
#     serializer_class = GoldLoanApprovalSerializer
#     permission_classes = [IsAuthenticated]

#     @swagger_auto_schema(
#         operation_description="Create or update Gold Loan Approval record. Note: 'approval_status' and 'loan_status' can ONLY be updated by staff/admin users. Regular users can update 'recommendation' and 'remarks'.",
#         request_body=GoldLoanApprovalSerializer,
#         responses={
#             201: openapi.Response(
#                 description="Success - Gold Loan Approval updated",
#                 examples={
#                     "application/json": {
#                         "status": "success",
#                         "message": "Gold Loan Approval updated successfully",
#                         "data": {
#                             "loan": 1,
#                             "approval_status": "PENDING",
#                             "loan_status": "DRAFT",
#                             "recommendation": "Recommend and remarks...",
#                             "remarks": "Check",
#                             "required_amount": "50000.00",
#                             "canvased_by": "Staff Name",
#                             "response_code": 201,
#                         },
#                         "note": "Status fields updated only if user is staff",
#                     }
#                 },
#             ),
#             400: "Validation failed",
#         },
#     )
#     def create(self, request, *args, **kwargs):
#         try:

#             loan = request.data.get("loan")
#             if not loan:
#                 serializer = self.get_serializer(data=request.data)
#                 defaults = {
#                     "recommendation": serializer.validated_data.get(
#                         "recommendation", ""
#                     ),
#                     "remarks": serializer.validated_data.get("remarks", ""),
#                 }

#                 # Only allow staff/admin to update status fields
#                 if request.user.is_staff:
#                     if "approval_status" in serializer.validated_data:
#                         defaults["approval_status"] = serializer.validated_data.get(
#                             "approval_status"
#                         )
#                     if "loan_status" in serializer.validated_data:
#                         defaults["loan_status"] = serializer.validated_data.get(
#                             "loan_status"
#                         )

#                 # Update GoldLoan fields (required_amount, canvased_by)
#                 loan_updated = False
#                 if "required_amount" in serializer.validated_data:
#                     loan.required_amount = serializer.validated_data["required_amount"]
#                     loan_updated = True
#                 if "canvased_by" in serializer.validated_data:
#                     loan.canvased_by = serializer.validated_data["canvased_by"]
#                     loan_updated = True


#                 if loan_updated:
#                     loan.save()

#                 # Use update_or_create to handle OneToOne correctly
#                 GoldLoanApproval.objects.update_or_create(loan=loan, defaults=defaults)

#             return Response(
#                 {
#                     "status": "success",
#                     "message": "Gold Loan Approval updated successfully",
#                     "response_code": status.HTTP_201_CREATED,
#                     "data": serializer.data,
#                     "note": (
#                         "Status fields updated only if user is staff"
#                         if not request.user.is_staff
#                         else "Full update performed"
#                     ),
#                 },
#                 status=status.HTTP_201_CREATED,
#             )

#             return Response(
#                 {
#                     "status": "failed",
#                     "message": "Validation failed",
#                     "details": serializer.errors,
#                     "response_code": status.HTTP_400_BAD_REQUEST,
#                 },
#                 status=status.HTTP_400_BAD_REQUEST,
#             )
#         except Exception as e:
#             return Response(
#                 {
#                     "status": "failed",
#                     "message": "An unexpected error occurred during Gold Loan Approval update.",
#                     "details": str(e),
#                     "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
#                 },
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             )

class GoldLoanItemCreateAPIView(APIView):
    """
    API view to update a Gold Loan Item with optional image management.
    """

    parser_classes = (FormParser,)
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Update a Gold Loan Item. Optionally add new images or remove existing ones by ID.",
        manual_parameters=[
            openapi.Parameter(
                "loan",
                openapi.IN_FORM,
                type=openapi.TYPE_INTEGER,
                required=False,
                description="loan id",
            ),
            openapi.Parameter(
                "gold_type",
                openapi.IN_FORM,
                type=openapi.TYPE_STRING,
                required=False,
                enum=["22K", "18K", "24K"],
            ),
            openapi.Parameter(
                "nature_of_item",
                openapi.IN_FORM,
                type=openapi.TYPE_STRING,
                required=False,
                enum=["WITH_STONE", "PLAIN", "STUDDED"],
            ),
            openapi.Parameter(
                "item_name",
                openapi.IN_FORM,
                type=openapi.TYPE_STRING,
                required=False,
                description="e.g., Chain, Ring",
            ),
            openapi.Parameter(
                "number_of_items",
                openapi.IN_FORM,
                type=openapi.TYPE_INTEGER,
                required=False,
            ),
            openapi.Parameter(
                "gross_weight",
                openapi.IN_FORM,
                type=openapi.TYPE_NUMBER,
                required=False,
                description="Weight in grams",
            ),
            openapi.Parameter(
                "stone_weight",
                openapi.IN_FORM,
                type=openapi.TYPE_NUMBER,
                required=False,
            ),
            openapi.Parameter(
                "less_weight",
                openapi.IN_FORM,
                type=openapi.TYPE_NUMBER,
                required=False,
            ),
            openapi.Parameter(
                "remark",
                openapi.IN_FORM,
                type=openapi.TYPE_STRING,
                required=False,
            ),
            openapi.Parameter(
                "images",
                openapi.IN_FORM,
                type=openapi.TYPE_STRING,
                required=False,
                description="New image URL(s) to add. Comma-separated or repeat field. e.g. http://domain.com/img1.jpg, http://domain.com/img2.jpg",
            ),
           
            openapi.Parameter(
                "item_id",
                openapi.IN_FORM,
                type=openapi.TYPE_INTEGER,
                required=False,
                description="Comma-separated IDs of GoldLoanItemImage records to delete. e.g. 1,2,5",
            ),
        ],
        responses={
            200: openapi.Response(
                description="Updated successfully",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan Item updated successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            ),
            400: "Validation failed",
            404: "Item not found",
        },
    )

    def post(self, request, *args, **kwargs):
        try:
            loan_id = request.data.get("loan")

            if not loan_id:
                return Response(
                    {
                        "status": "failed",
                        "message": "Validation failed",
                        "details": {"loan": "This field is required."},
                        "response_code": status.HTTP_400_BAD_REQUEST,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            gross_weight = request.data.get("gross_weight")
            stone_weight = request.data.get("stone_weight")
            less_weight = request.data.get("less_weight")

            gross_weight = Decimal(str(gross_weight).strip())
            if gross_weight.as_tuple().exponent < -3:
                return Response(
                            {
                                "status": "failed",
                                "message": "Gross weight supports up to 3 decimal places only.",
                                "details": "Validation failed",
                                "response_code": status.HTTP_400_BAD_REQUEST,
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            
            stone_weight = Decimal(str(stone_weight).strip())
            if stone_weight.as_tuple().exponent < -3:
                return Response(
                            {
                                "status": "failed",
                                "message": "Stone weight supports up to 3 decimal places only.",
                                "details": "Validation failed",
                                "response_code": status.HTTP_400_BAD_REQUEST,
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            less_weight = Decimal(str(less_weight).strip())
            if less_weight.as_tuple().exponent < -3:
                return Response(
                            {
                                "status": "failed",
                                "message": "Less weight supports up to 3 decimal places only.",
                                "details": "Validation failed",
                                "response_code": status.HTTP_400_BAD_REQUEST,
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )

            # ── Upsert: check if item already exists for this loan ────────
            item_id = request.data.get("item_id")
            existing_item = GoldLoanItem.objects.filter(pk=item_id).first()
            is_update = existing_item is not None

            serializer = GoldLoanItemSerializer( 
                existing_item,      # None → create,  instance → update
                data=request.data,
                partial=is_update,  # partial only when updating
            )

            if not serializer.is_valid():
                return Response(
                    {
                        "status": "failed",
                        "message": "Validation failed",
                        "details": serializer.errors,
                        "response_code": status.HTTP_400_BAD_REQUEST,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            with transaction.atomic():
                item = serializer.save()

                # ── Remove images (update path only) ──────────────────────
                if is_update:
                    GoldLoanItemImage.objects.filter(item=item).delete()
                image_urls = request.data.get("images", "")
                if image_urls:
                    image_list = [img.strip() for img in image_urls.split(",") if img.strip()]
                    # Delete existing images not in the new list
                    for image_list in image_list:

                        GoldLoanItemImage.objects.create(item=item, image=image_list)  # Add new image

            # ── Recalculate eligible amount after item save ────────────────
            eligible_amount = calculate_eligible_amount(item.loan)

            response_code = status.HTTP_200_OK if is_update else status.HTTP_201_CREATED
            message = (
                "Gold Loan Item updated successfully"
                if is_update
                else "Gold Loan Item and images created successfully"
            )

            return Response(
                {
                    "status": "success",
                    "message": message,
                    "response_code": response_code,
                    "data": serializer.data,
                    "eligible_amount": str(eligible_amount) if eligible_amount is not None else None,
                },
                status=response_code,
            )

        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": str(e),
                    "details":"An unexpected error occurred during Gold Loan Item creation.",
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    

# class GoldLoanItemCreateAPIView(APIView):
#     """
#     API view to create a single Gold Loan Item with multiple images.
#     """

#     parser_classes = ( FormParser,)
#     permission_classes = [IsAuthenticated]

#     @swagger_auto_schema(
#         operation_description="Create a single Gold Loan Item and its images in one call using multipart/form-data. Multiple files can be sent under the 'images' field.",
#         manual_parameters=[
#             openapi.Parameter(
#                 "loan",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_INTEGER,
#                 required=True,
#                 description="Parent ID of Gold Loan",
#             ),
#             openapi.Parameter('packet_serial_number', openapi.IN_FORM, type=openapi.TYPE_STRING, required=True, description="Unique tag for the packet"),
#             openapi.Parameter(
#                 "gold_type",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_STRING,
#                 required=True,
#                 enum=["22K", "18K", "24K"],
#             ),
#             openapi.Parameter(
#                 "nature_of_item",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_STRING,
#                 required=True,
#                 enum=["WITH_STONE", "PLAIN", "STUDDED"],
#             ),
#             openapi.Parameter(
#                 "item_name",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_STRING,
#                 required=True,
#                 description="e.g., Chain, Ring",
#             ),
#             openapi.Parameter(
#                 "number_of_items",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_INTEGER,
#                 required=True,
#             ),
#             openapi.Parameter(
#                 "gross_weight",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_NUMBER,
#                 required=True,
#                 description="Weight in grams",
#             ),
#             openapi.Parameter(
#                 "stone_weight",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_NUMBER,
#                 required=False,
#                 default=0.00,
#             ),
#             openapi.Parameter(
#                 "less_weight",
#                 openapi.IN_FORM,
#                 type=openapi.TYPE_NUMBER,
#                 required=False,
#                 default=0.00,
#             ),
#             openapi.Parameter(
#                 "remark", openapi.IN_FORM, type=openapi.TYPE_STRING, required=False
#             ),
#             openapi.Parameter(
#     "images",
#     openapi.IN_FORM,
#     type=openapi.TYPE_STRING,  # ✅ string URL, not file
#     required=False,
#     description="Image URL/path returned by upload API (repeat for multiple). e.g. http://domain.com/ , http://domain.com/",
# ),
#         ],
#         responses={
#             201: openapi.Response(
#                 description="Created successfully",
#                 examples={
#                     "application/json": {
#                         "status": "success",
#                         "message": "Gold Loan Item and images created successfully",
#                         "response_code": 201,
#                         "data": {},
#                     }
#                 },
#             ),
#             400: "Validation failed",
#         },
#     )
#     def post(self, request, *args, **kwargs):
#         try:
#             serializer = GoldLoanItemSerializer(data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     item = serializer.save()

#                     # Fetch multiple images from FILES
#                     images = request.data.get("images")

#                     image_list = []

#                     # 🔥 case 1: already a list (your current case)
#                     if isinstance(images, list):
#                         image_list = images

#                     # 🔥 case 2: comma-separated string (fallback)
#                     elif isinstance(images, str):
#                         image_list = [img.strip() for img in images.split(",") if img.strip()]

#                     # 🔥 save
#                     for img_url in image_list:
#                         GoldLoanItemImage.objects.create(
#                             item=item,
#                             image=img_url
#                         )

#                 return Response(
#                     {
#                         "status": "success",
#                         "message": "Gold Loan Item and images created successfully",
#                         "response_code": status.HTTP_201_CREATED,
#                         "data": serializer.data,
#                     },
#                     status=status.HTTP_201_CREATED,
#                 )

#             return Response(
#                 {
#                     "status": "failed",
#                     "message": "Validation failed",
#                     "details": serializer.errors,
#                     "response_code": status.HTTP_400_BAD_REQUEST,
#                 },
#                 status=status.HTTP_400_BAD_REQUEST,
#             )
#         except Exception as e:
#             return Response(
#                 {
#                     "status": "failed",
#                     "message": "An unexpected error occurred during Gold Loan Item creation.",
#                     "details": str(e),
#                     "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
#                 },
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             )


class GoldLoanChargesPostAPIView(generics.CreateAPIView):
    """
    API view to create or update Gold Loan Charges and Payments details.
    """

    queryset = GoldLoanCharges.objects.all()
    serializer_class = GoldLoanChargesSerializer
    parser_classes = (MultiPartParser, FormParser)
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Create or update Gold Loan Charges. Fields like total_charges and net_disbursed_amount are auto-calculated.",
        request_body=GoldLoanChargesSerializer,
        responses={
            201: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Charges and payments saved successfully",
                        "data": {
                            "loan": 1,
                            "token_charges": "100.00",
                            "processing_fee": "200.00",
                            "admin_charges": "50.00",
                            "total_charges": "350.00",
                            "net_disbursed_amount": "49650.00",
                            "payment_mode": "CASH",
                            "approval_method": "MANUAL",
                            "response_code": 201,
                        },
                    }
                },
            ),
            400: "Validation failed",
        },
    )

    def create(self, request, *args, **kwargs):

        try:
            instance = GoldLoanCharges.objects.filter(
                loan=request.data.get('loan')
            ).first()
            # UPDATE
            if instance:

                serializer = self.get_serializer(
                    instance,
                    data=request.data,
                    partial=True
                )

            # CREATE
            else:

                serializer = self.get_serializer(
                    data=request.data
                )

            if serializer.is_valid():

                serializer.save()

                return Response(
                    {
                        "status": "success",
                        "message": "Charges and payments saved successfully",
                        "response_code": status.HTTP_201_CREATED,
                        "data": serializer.data,
                    },
                    status=status.HTTP_201_CREATED,
                )

            return Response(
                {
                    "status": "failed",
                    "message": "Validation failed",
                    "details": serializer.errors,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        except Exception as e:

            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred during Gold Loan Charges saving.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # def create(self, request, *args, **kwargs):
    #     try:
    #         serializer = self.get_serializer(data=request.data)
    #         instance = GoldLoanCharges.objects.filter(loan=request.data['loan']).first()
    #         if instance:
    #             serializer.update()
    #         else:
    #             if serializer.is_valid():
    #                 instance = serializer.save()
    #         return Response(
    #             {
    #                 "status": "success",
    #                 "message": "Charges and payments saved successfully",
    #                 "response_code": status.HTTP_201_CREATED,
    #                 "data": serializer.data,
    #             },
    #             status=status.HTTP_201_CREATED,
    #         )

    #         return Response(
    #             {
    #                 "status": "failed",
    #                 "message": "Validation failed",
    #                 "details": serializer.errors,
    #                 "response_code": status.HTTP_400_BAD_REQUEST,
    #             },
    #             status=status.HTTP_400_BAD_REQUEST,
    #         )
    #     except Exception as e:
    #         return Response(
    #             {
    #                 "status": "failed",
    #                 "message": "An unexpected error occurred during Gold Loan Charges saving.",
    #                 "details": str(e),
    #                 "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
    #             },
    #             status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    #         )




# ── Standalone Detail & Update APIs ───────────────────────────


# 1. Gold Loan Header
class GoldLoanRetrieveAPIView(generics.RetrieveAPIView):
    """Standalone API to retrieve a single Gold Loan header detail."""

    queryset = GoldLoan.objects.all()
    serializer_class = GoldLoanHeaderGETSerializer  # Using comprehensive GET serializer
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Retrieve a single Gold Loan header detail by ID.",
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan details fetched successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response(
            {
                "status": "success",
                "message": "Gold Loan details fetched successfully",
                "response_code": status.HTTP_200_OK,
                "data": serializer.data,
            }
        )


class GoldLoanUpdateAPIView(generics.UpdateAPIView):
    """Standalone API to update a Gold Loan header detail."""

    queryset = GoldLoan.objects.all()
    serializer_class = GoldLoanUpdateSerializer
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Update Gold Loan header fields.",
        request_body=GoldLoanUpdateSerializer,
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan updated successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop("partial", True)
            instance = self.get_object()
            serializer = self.get_serializer(
                instance, data=request.data, partial=partial
            )
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response(
                    {
                        "status": "success",
                        "message": "Gold Loan updated successfully",
                        "response_code": status.HTTP_200_OK,
                        "data": serializer.data,
                    }
                )
            return Response(
                {
                    "status": "failed",
                    "message": "Validation failed",
                    "details": serializer.errors,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred during Gold Loan update.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# 2. Gold Loan Items
class GoldLoanItemListView(generics.ListAPIView):
    """Standalone API to list all items for a specific Gold Loan."""

    serializer_class = GoldLoanItemSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        loan_id = self.kwargs.get("loan_id")
        return GoldLoanItem.objects.filter(loan_id=loan_id)

    @swagger_auto_schema(
        operation_description="List all items associated with a specific Gold Loan.",
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Items for loan fetched successfully",
                        "response_code": 200,
                        "count": 1,
                        "data": [],
                    }
                },
            )
        },
    )
    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        serializer = self.get_serializer(queryset, many=True)
        return Response(
            {
                "status": "success",
                "message": f"Items for loan {self.kwargs.get('loan_id')} fetched successfully",
                "response_code": status.HTTP_200_OK,
                "count": queryset.count(),
                "data": serializer.data,
            }
        )


class GoldLoanItemRetrieveAPIView(generics.ListAPIView):
    """Standalone API to retrieve all Gold Loan Items for a specific loan."""

    serializer_class = GoldLoanItemSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        loan_id = self.kwargs.get("loan_id")
        return GoldLoanItem.objects.filter(loan_id=loan_id).prefetch_related("images")  # Prefetch images for efficiency

    @swagger_auto_schema(
        operation_description="Retrieve all items for a specific Gold Loan by loan ID.",
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Items fetched successfully",
                        "response_code": 200,
                        "count": 1,
                        "data": [],
                    }
                },
            )
        },
    )
    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        serializer = self.get_serializer(queryset, many=True)
        return Response(
            {
                "status": "success",
                "message": f"Items for loan {self.kwargs.get('loan_id')} fetched successfully",
                "response_code": status.HTTP_200_OK,
                "count": queryset.count(),
                "data": serializer.data,
            }
        )


class GoldLoanItemUpdateAPIView(generics.UpdateAPIView):
    """Standalone API to update a specific Gold Loan Item."""

    queryset = GoldLoanItem.objects.all()
    serializer_class = GoldLoanItemUpdateSerializer
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Update a specific Gold Loan Item.",
        request_body=GoldLoanItemUpdateSerializer,
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan Item updated successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def update(self, request, *args, **kwargs):
        try:
            gross_weight = request.data.get("gross_weight")
            stone_weight = request.data.get("stone_weight")
            less_weight = request.data.get("less_weight")

            gross_weight = Decimal(str(gross_weight).strip())
            if gross_weight.as_tuple().exponent < -3:
                return Response(
                            {
                                "status": "failed",
                                "message": "Gross weight supports only 3 decimal places.",
                                "details": "Validation failed",
                                "response_code": status.HTTP_400_BAD_REQUEST,
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            
            stone_weight = Decimal(str(stone_weight).strip())
            if stone_weight.as_tuple().exponent < -3:
                return Response(
                            {
                                "status": "failed",
                                "message": "Stone weight supports only 3 decimal places.",
                                "details": "Validation failed",
                                "response_code": status.HTTP_400_BAD_REQUEST,
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            less_weight = Decimal(str(less_weight).strip())
            if less_weight.as_tuple().exponent < -3:
                return Response(
                            {
                                "status": "failed",
                                "message": "Less weight supports only 3 decimal places.",
                                "details": "Validation failed",
                                "response_code": status.HTTP_400_BAD_REQUEST,
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            
            partial = kwargs.pop("partial", True)
            instance = self.get_object()
            serializer = self.get_serializer(
                instance, data=request.data, partial=partial
            )
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response(
                    {
                        "status": "success",
                        "message": "Gold Loan Item updated successfully",
                        "response_code": status.HTTP_200_OK,
                        "data": serializer.data,
                    }
                )
            return Response(
                {
                    "status": "failed",
                    "message": "Validation failed",
                    "details": serializer.errors,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": str(e),
                    "details":"An unexpected error occurred during Gold Loan Item update.",
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ── Image Update & Delete ─────────────────────────────────────────────────────

class GoldLoanItemImageUpdateAPIView(APIView):
    """
    PATCH /v1/patch/item/image/<pk>/
    Replace the image of a GoldLoanItemImage record.
    Deletes the OLD file from S3/local before saving the new path.
    Send the new file_path (from the upload API) in the request body.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Update the image path of a GoldLoanItemImage record. "
            "The old file is deleted from storage automatically. "
            "First upload the new file using POST /v1/post/upload/, "
            "then pass the returned file_path here."
        ),
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            properties={
                "image": openapi.Schema(
                    type=openapi.TYPE_STRING,
                    description="New file path or S3 URL from the upload API",
                    example="gold_loan/items/newfile_uuid.jpg",
                ),
                "label": openapi.Schema(
                    type=openapi.TYPE_STRING,
                    description="Optional display label e.g. IMG1",
                    example="IMG1",
                ),
            },
            required=["image"],
        ),
        responses={
            200: openapi.Response(
                description="Image updated successfully",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Image updated successfully. Old file deleted.",
                        "response_code": 200,
                        "data": {"id": 1, "image": "gold_loan/items/abc.jpg", "label": "IMG1"},
                    }
                },
            ),
            404: "Image record not found",
        },
    )
    def patch(self, request, pk, *args, **kwargs):
        try:
            image_record = GoldLoanItemImage.objects.get(pk=pk)
        except GoldLoanItemImage.DoesNotExist:
            return Response(
                {
                    "status": "failed",
                    "message": f"Image record with id {pk} not found.",
                    "response_code": status.HTTP_404_NOT_FOUND,
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        new_image = request.data.get("image")
        new_label = request.data.get("label")

        if not new_image:
            return Response(
                {
                    "status": "failed",
                    "message": "'image' field is required. Upload the file first using POST /v1/post/upload/ and pass the returned file_path here.",
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Delete old file only if image is actually changing ────────────────
        old_image = image_record.image
        if old_image and old_image != new_image:
            delete_file(old_image)

        # ── Update the record ─────────────────────────────────────────────────
        image_record.image = new_image
        if new_label is not None:
            image_record.label = new_label
        image_record.save()

        return Response(
            {
                "status": "success",
                "message": "Image updated successfully. Old file deleted from storage.",
                "response_code": status.HTTP_200_OK,
                "data": GoldLoanItemImageSerializer(image_record).data,
            },
            status=status.HTTP_200_OK,
        )


class GoldLoanItemImageDeleteAPIView(APIView):
    """
    DELETE /v1/delete/item/image/<pk>/
    Delete a GoldLoanItemImage record AND its file from S3/local storage.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Delete a GoldLoanItemImage record and its file from storage (S3 or local).",
        responses={
            200: openapi.Response(
                description="Deleted successfully",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Image record and file deleted successfully.",
                        "response_code": 200,
                    }
                },
            ),
            404: "Image record not found",
        },
    )
    def delete(self, request, pk, *args, **kwargs):
        try:
            image_record = GoldLoanItemImage.objects.get(pk=pk)
        except GoldLoanItemImage.DoesNotExist:
            return Response(
                {
                    "status": "failed",
                    "message": f"Image record with id {pk} not found.",
                    "response_code": status.HTTP_404_NOT_FOUND,
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        # ── Delete file from storage first, then delete DB record ─────────────
        file_path = image_record.image
        image_record.delete()          # delete DB record
        delete_file(file_path)         # delete actual file from S3/local

        return Response(
            {
                "status": "success",
                "message": "Image record and file deleted successfully.",
                "response_code": status.HTTP_200_OK,
            },
            status=status.HTTP_200_OK,
        )


# 3. Gold Loan Test & Approval Update
class GoldLoanTestRetrieveAPIView(generics.RetrieveAPIView):
    """Standalone API to retrieve test record for a Gold Loan."""

    serializer_class = GoldLoanItemAndTestSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "loan_id"

    @swagger_auto_schema(
        operation_description="Retrieve test record for a Gold Loan.",
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Test record fetched successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def retrieve(self, request, *args, **kwargs):
        try:
            loan_id = self.kwargs.get("loan_id")
            instance = GoldLoanItem.objects.prefetch_related("test_item").filter(
                loan__id=loan_id
            )

            if not instance:
                return Response(
                    {
                        "status": "failed",
                        "message": f"No item found for loan {loan_id}.",
                        "response_code": status.HTTP_404_NOT_FOUND,
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )

            serializer = self.get_serializer(instance,many=True)
            return Response(
                {
                    "status": "success",
                    "message": "Test record fetched successfully",
                    "response_code": status.HTTP_200_OK,
                    "data": serializer.data,
                },
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred while fetching the test record.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )



class GoldLoanTestUpdateAPIView(generics.UpdateAPIView):
    """Standalone API to update test record for a Gold Loan."""

    serializer_class = GoldLoanTestSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "loan_id"

    @swagger_auto_schema(
        operation_description="Update test record for a Gold Loan.",
        request_body=GoldLoanTestSerializer,
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan Test updated successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def patch(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    def get_queryset(self):
        return GoldLoanTest.objects.all()


class GoldLoanApprovalUpdateAPIView(generics.UpdateAPIView):
    """Standalone API to update approval details for a Gold Loan."""

    serializer_class = GoldLoanApprovalSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "loan_id"

    def get_queryset(self):
        return GoldLoanApproval.objects.all()

    @swagger_auto_schema(
        operation_description="Update approval status/details for a Gold Loan. Note: status fields are staff-only.",
        request_body=GoldLoanApprovalSerializer,
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            201: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan Approval updated successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop("partial", True)
            instance = self.get_object()
            serializer = self.get_serializer(
                instance, data=request.data, partial=partial
            )
            if serializer.is_valid():
                # Respect staff-only field logic from the original POST API
                if not request.user.is_staff:
                    serializer.validated_data.pop("approval_status", None)
                    serializer.validated_data.pop("loan_status", None)

                serializer.save()
                return Response(
                    {
                        "status": "success",
                        "message": "Gold Loan Approval updated successfully",
                        "response_code": status.HTTP_200_OK,
                        "data": serializer.data,
                        "note": (
                            "Status fields updated only if user is staff"
                            if not request.user.is_staff
                            else "Full update performed"
                        ),
                    }
                )
            return Response(
                {
                    "status": "failed",
                    "message": "Validation failed",
                    "details": serializer.errors,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred during Gold Loan Approval update.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# 4. Gold Loan Charges
class GoldLoanChargesRetrieveAPIView(generics.RetrieveAPIView):
    """Standalone API to retrieve charges record for a Gold Loan."""

    serializer_class = GoldLoanChargesSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "loan_id"

    @swagger_auto_schema(
        operation_description="Retrieve charges record for a Gold Loan.",
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Charges record fetched successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def get(self, request, *args, **kwargs):
        try:
            return self.retrieve(request, *args, **kwargs)
        except Http404:
            return Response(
                {
                    "status": "success",
                    "message": "No charges record found for this loan.",
                    "response_code": 200,
                    "data": {}
                },
                status=status.HTTP_200_OK
            )

    def get_queryset(self):
        return GoldLoanCharges.objects.all()


class GoldLoanChargesUpdateAPIView(generics.UpdateAPIView):
    """Standalone API to update charges record for a Gold Loan."""

    serializer_class = GoldLoanChargesUpdateSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "loan_id"

    def get_queryset(self):
        return GoldLoanCharges.objects.all()

    @swagger_auto_schema(
        operation_description="Update charges record for a Gold Loan with recalculation.",
        request_body=GoldLoanChargesUpdateSerializer,
        manual_parameters=[
            openapi.Parameter(
                "loan_id",
                openapi.IN_PATH,
                description="ID of the Gold Loan",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan Charges updated successfully",
                        "response_code": 200,
                        "data": {},
                    }
                },
            )
        },
    )
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop("partial", True)
            instance = self.get_object()
            serializer = self.get_serializer(
                instance, data=request.data, partial=partial
            )
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response(
                    {
                        "status": "success",
                        "message": "Gold Loan Charges updated successfully",
                        "response_code": status.HTTP_200_OK,
                        "data": serializer.data,
                    }
                )
            return Response(
                {
                    "status": "failed",
                    "message": "Validation failed",
                    "details": serializer.errors,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred during Gold Loan Charges update.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class GoldLoanListAPIView(APIView):
    """
    Standalone API to list Gold Loans for the UI table.
    Fields: Sl.No, Gold Loan Number, Customer Name, Mobile Number, Amount, Status.
    """

    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Get a list of all Gold Loans with fields required for the UI table.",
        responses={
            200: openapi.Response(
                description="Success - returns list of loans",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Gold Loan list fetched successfully",
                        "response_code": 200,
                        "data": [
                            {
                                "sl_no": 1,
                                "gold_loan_number": "GL-2026-1001",
                                "customer_name": "Rahul Das",
                                "customer_id": "27",
                                # "mobile_number": "99XXXXXXXX",
                                "amount": "175000.00",
                                "status": "Approved",
                                "loan_id": 1,
                            }
                        ],
                    }
                },
            )
        },
    )
    def get(self, request, *args, **kwargs):
        try:
            loans_query = (
                GoldLoan.objects.select_related("approval", "charges")
                .all()
                .order_by("-created_at")
            )

            paginator = PageNumberPagination()
            page = paginator.paginate_queryset(loans_query, request)

            # Get current page number and page size for Sl.No calculation
            page_number = int(request.query_params.get("page", 1))
            page_size = paginator.get_page_size(request)
            start_index = (page_number - 1) * page_size if page_size else 0

            list_data = []
            if page is not None:
                for index, loan in enumerate(page, start=1):
                    # Safely get status label
                    status_label = "Pending"

                    if hasattr(loan, "approval") and loan.approval.approval_status:
                        status_label = loan.approval.get_approval_status_display()

                    mobile = loan.customer_mobile if hasattr(loan, "customer_mobile") else None

                    list_data.append(
                        {   "id": loan.id,
                            "sl_no": start_index + index,
                            "gold_loan_number": loan.gold_loan_number or "N/A",
                            "customer_name": loan.customer or "N/A",
                            "mobile_number": mobile or "N/A",
                            "customer_id": loan.customer_id,
                            "amount": loan.required_amount or "0.00",
                            "status": status_label,
                            "loan_id": loan.id,
                        }
                    )
                return paginator.get_paginated_response(list_data)

            # Fallback for non-paginated (though should be paginated by default now)
            for index, loan in enumerate(loans_query, start=1):
                # ... same logic as before ...
                status_label = "Pending"
                if hasattr(loan, "approval") and loan.approval.approval_status:
                    status_label = loan.approval.get_approval_status_display()
                mobile = None

                list_data.append(
                    {
                        "sl_no": index,
                        "gold_loan_number": loan.gold_loan_number or "N/A",
                        "customer_name": loan.customer or "N/A",
                        "mobile_number": mobile or "N/A",
                        "amount": loan.approved_amount or "0.00",
                        "status": status_label,
                        "loan_id": loan.id,
                    }
                )

            return Response(
                {
                    "status": "success",
                    "message": "Gold Loan list fetched successfully",
                    "response_code": status.HTTP_200_OK,
                    "data": list_data,
                },
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred while fetching the loan list.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class GoldLoanSearchAPIView(APIView):

    permission_classes = [IsAuthenticated]

    # ── Valid status values the frontend can pass ──────────────────────────────
    VALID_STATUSES = ["pending", "approved", "rejected", "cancelled", "approval_requested"]

    @swagger_auto_schema(
        operation_description=(
            "Search/list gold loans filtered by status tab.\n\n"
            "Pass `status` to switch tabs:\n"
            "- **pending**   → Pending Loan Details  (customer_id, customer_name, mobile_number, loan_date, requested_amount, approval_status)\n"
            "- **approved**  → Approved Loan Details (gold_loan_number, customer_name, requested_amount, approved_amount, approval_status, loan_status)\n"
            "- **rejected**  → Rejected Loan Details (customer_id, customer_name, mobile_number, loan_date, requested_amount, loan_status)\n"
            "- **cancelled** → Cancelled Loan Details (gold_loan_number, customer_name, approved_amount, reason_for_cancelling, loan_status)\n\n"
            "Optional search filters: `gold_loan_number`, `customer`, `customer_mobile`."
        ),
        manual_parameters=[
            openapi.Parameter(
                "approval_status",
                openapi.IN_QUERY,
                type=openapi.TYPE_STRING,
                required=True,
                description="Tab to display: pending | approved | rejected | cancelled | approval_requested",
                enum=["pending", "approved", "rejected", "cancelled", "approval_requested"],
            ),
            openapi.Parameter(
                "gold_loan_number",
                openapi.IN_QUERY,
                type=openapi.TYPE_STRING,
                required=False,
                description="Search by Gold Loan Number (partial match)",
            ),
            openapi.Parameter(
                "customer",
                openapi.IN_QUERY,
                type=openapi.TYPE_STRING,
                required=False,
                description="Search by Customer Name ",
            ),
            openapi.Parameter(
                "customer_mobile",
                openapi.IN_QUERY,
                type=openapi.TYPE_STRING,
                required=False,
                description="Search by Customer Mobile (with or without +91)",
            ),
            openapi.Parameter(
                "customer_code",
                openapi.IN_QUERY,
                type=openapi.TYPE_STRING,
                required=False,
                description="Search by Customer Code (user_code from Customer module, e.g. CUST001)",
            ),
            openapi.Parameter(
                "loan_status",
                openapi.IN_QUERY,
                type=openapi.TYPE_STRING,
                required=False,
                description="Filter by loan status: PENDING | ACTIVE | CLOSED | OVERDUE",
                enum=["PENDING", "ACTIVE", "CLOSED", "OVERDUE"],
            ),
        ],
        responses={
            200: openapi.Response(description="Paginated list of loans for the requested status tab"),
            400: openapi.Response(description="Invalid status value"),
        },
    )
    def get(self, request):
        # Support multi-value: ?approval_status=pending&approval_status=approval+requested
        # Each value is normalised: lowercased, stripped, spaces→underscores
        raw_statuses = request.query_params.getlist("approval_status")
        statuses = [s.strip().lower().replace(" ", "_") for s in raw_statuses if s.strip()]
        if not statuses:
            return Response(
                {
                    "status": "failed",
                    "message": f"'approval_status' query param is required. Valid values: {', '.join(self.VALID_STATUSES)}",
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        invalid = [s for s in statuses if s not in self.VALID_STATUSES]
        if invalid:
            return Response(
                {
                    "status": "failed",
                    "message": f"Invalid status value(s): {', '.join(invalid)}. Valid values: {', '.join(self.VALID_STATUSES)}",
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Use first value to determine the primary "tab"
        primary = statuses[0]
        unique_statuses = list(dict.fromkeys(statuses))   # deduplicated, order-preserved

        # ── Base queryset ──────────────────────────────────────────────────────
        qs = GoldLoan.objects.select_related("approval").order_by("-created_at")

        # ── Status-based filter ────────────────────────────────────────────────
        if primary == "pending":
            if len(statuses) == 1:
                # ?approval_status=pending  (single occurrence)
                # Broad "pending" tab: no approval yet  OR  PENDING  OR  APPROVAL_REQUESTED
                qs = qs.filter(
                    Q(approval__isnull=True) |
                    Q(approval__approval_status=GoldLoanApproval.ApprovalStatus.PENDING) |
                    Q(approval__approval_status=GoldLoanApproval.ApprovalStatus.APPROVAL_REQUESTED)
                )
            elif "approval_requested" in unique_statuses:
                # ?approval_status=pending&approval_status=approval+requested
                # Only APPROVAL_REQUESTED loans
                qs = qs.filter(
                    approval__approval_status=GoldLoanApproval.ApprovalStatus.APPROVAL_REQUESTED
                )
            else:
                # ?approval_status=pending&approval_status=pending  (repeated → strict)
                # Strict PENDING only (no approval yet OR PENDING)
                qs = qs.filter(
                    Q(approval__isnull=True) |
                    Q(approval__approval_status=GoldLoanApproval.ApprovalStatus.PENDING)
                )

        elif primary == "approval_requested":
            qs = qs.filter(
                approval__approval_status=GoldLoanApproval.ApprovalStatus.APPROVAL_REQUESTED
            )
        elif primary == "approved":
            qs = qs.filter(
                approval__approval_status=GoldLoanApproval.ApprovalStatus.APPROVED
            )
        elif primary == "rejected":
            qs = qs.filter(
                approval__approval_status=GoldLoanApproval.ApprovalStatus.REJECTED
            )
        elif primary == "cancelled":
            qs = qs.filter(
                approval__loan_status=GoldLoanApproval.LoanStatus.CLOSED
            )


        # ── Optional search filters (apply to all tabs) ────────────────────────
        gold_loan_number = request.query_params.get("gold_loan_number")
        customer         = request.query_params.get("customer")
        customer_mobile  = request.query_params.get("customer_mobile")
        customer_code    = request.query_params.get("customer_code")
        loan_status      = request.query_params.get("loan_status")


        if gold_loan_number:
            qs = qs.filter(gold_loan_number__icontains=gold_loan_number)

        if customer:
            qs = qs.filter(customer__icontains=customer)

        # if customer:
        #     # ── Trigram fuzzy name search ────────────────────────────────────
        #     customer_normalised = " ".join(customer.split())  # collapse spaces
        #     qs = (
        #         qs.annotate(
        #             name_similarity=TrigramWordSimilarity(customer_normalised, "customer")
        #         )
        #         .filter(name_similarity__gt=0.2)
        #         .order_by("-name_similarity", "-created_at")
        #     )

        if loan_status:
            qs = qs.filter(approval__loan_status__iexact=loan_status)
        
        if customer_mobile:
            mobile = customer_mobile.replace(" ", "").replace("+91", "")
            qs = qs.filter(
                Q(customer_mobile__icontains=mobile) |
                Q(customer_mobile__icontains="+91" + mobile)
            )

        if customer_code:
            qs = qs.filter(customer_code=customer_code)
            if not qs:
                # ── Look up the customer ID from the Customer Service by user_code ──
                resolved_customer_id = fetch_customer_id_by_code(customer_code.strip())
                if resolved_customer_id:
                    qs = qs.filter(customer_id=resolved_customer_id)
                else:
                    # user_code not found in Customer Service → return empty result
                    qs = qs.none()

        # ── Pagination ─────────────────────────────────────────────────────────
        paginator = PageNumberPagination()
        paginator.page_size = 10
        page = paginator.paginate_queryset(qs, request)

        data = []

        for index, loan in enumerate(page, start=1):
            approval     = getattr(loan, "approval", None)
            appr_status  = getattr(approval, "approval_status", GoldLoanApproval.ApprovalStatus.PENDING)
            loan_status_val = getattr(approval, "loan_status", GoldLoanApproval.LoanStatus.PENDING)

            # ── Shape response based on status tab ─────────────────────────────
            if primary in ("pending", "approval_requested"):
                row = {
                    "sl_no":            index,
                    "loan_id":          loan.id,
                    "customer_id":      loan.customer_id,
                    "customer_name":    loan.customer,
                    "mobile_number":    loan.customer_mobile,
                    "loan_date":        str(loan.loan_date) if loan.loan_date else None,
                    "requested_amount": format_decimal_test(loan.required_amount or "0"),
                    "approval_status":  appr_status,
                }

            elif primary == "approved":
                row = {
                    "sl_no":            index,
                    "loan_id":          loan.id,
                    "gold_loan_number": loan.gold_loan_number,
                    "customer_id":      loan.customer_id,
                    "customer_name":    loan.customer,
                    "requested_amount": format_decimal_test(loan.required_amount or "0"),
                    "approved_amount":  format_decimal_test(loan.approved_amount or "0"),
                    "approval_status":  appr_status,
                    "loan_status":      loan_status_val,
                }

            elif primary == "rejected":
                row = {
                    "sl_no":            index,
                    "loan_id":          loan.id,
                    "customer_id":      loan.customer_id,
                    "customer_name":    loan.customer,
                    "mobile_number":    loan.customer_mobile,
                    "loan_date":        str(loan.loan_date) if loan.loan_date else None,
                    "requested_amount": format_decimal_test(loan.required_amount or "0"),
                    "loan_status":      loan_status_val,
                }

            elif primary == "cancelled":
                row = {
                    "sl_no":                index,
                    "loan_id":              loan.id,
                    "gold_loan_number":     loan.gold_loan_number,
                    "customer_id":          loan.customer_id,
                    "customer_name":        loan.customer,
                    "approved_amount":      format_decimal_test(loan.approved_amount or "0"),
                    "reason_for_cancelling": getattr(approval, "remarks", None),
                    "loan_status":          loan_status_val,
                }
            else:
                row = {}  # safety fallback — prevents UnboundLocalError

            row['customer_code'] = loan.customer_code
            data.append(row)

        return paginator.get_paginated_response({
            "status":        "success",
            "message":       f"{primary.capitalize()} loan list fetched successfully",
            "response_code": status.HTTP_200_OK,
            "data":          data,
        })



class CustomerLoanCountAPIView(APIView):
    """
    Get the count of gold loans for a specific customer.
    """

    permission_classes = [AllowAny]

    @swagger_auto_schema(
        operation_description="Get the count of gold loans for a specific customer.",
        manual_parameters=[
            openapi.Parameter(
                "id",
                openapi.IN_PATH,
                description="Customer ID",
                type=openapi.TYPE_INTEGER,
                required=True,
            ),
        ],
        responses={
            200: openapi.Response(
                description="Success - returns loan count",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Loan count fetched successfully",
                        "response_code": 200,
                        "data": {
                            "customer_id": 1,
                            "loan_count": 5,
                            "total_loan_amount": "500000.00",
                            "total_active_loan_count": 3,
                        },
                    }
                },
            ),
            404: "Customer not found",
        },
    )
    def get(self, request, id, *args, **kwargs):
        try:
            # Count the number of gold loans for the given customer ID
            loan_count = GoldLoan.objects.filter(customer_id=id).count()
            total_loan_amount = GoldLoan.objects.filter(customer_id=id).aggregate(
                total_amount=Sum("outstanding")
            )["total_amount"]

            # Count loans where the related approval has loan_status = ACTIVE
            active_loans_qs = GoldLoan.objects.filter(
                customer_id=id, approval__loan_status="ACTIVE",approval__approval_status="APPROVED"
            )
            total_active_loan_count = active_loans_qs.count()
            total_active_loan_amount = active_loans_qs.aggregate(
                total_amount=Sum("outstanding")
            )["total_amount"]

            return Response(
                {
                    "status": "success",
                    "message": "Loan count fetched successfully",
                    "response_code": status.HTTP_200_OK,
                    "data": {
                        "customer_id": id,
                        "loan_count": loan_count,
                        "total_loan_amount": total_loan_amount,
                        "total_active_loan_count": total_active_loan_count,
                        "total_active_loan_amount": total_active_loan_amount,
                    },
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred while fetching the loan count.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

class TestPendingDataAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Create pending test data for a Gold Loan.",
        request_body=TestPendingDataSerializer,
        responses={
            201: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Pending test data created successfully",
                        "response_code": 201,
                        "data": {
                            "id": 1,
                            "loan": 1,
                            "appraiser_id": 123,
                            "appraiser_name": "John Doe",
                            "test_date": "2024-07-01T12:00:00Z",
                        },
                    }
                },
            ),
            400: "Validation failed",
        },
    )

    def post(self, request, *args, **kwargs):
        try:
            loan_data = request.data.get("loan")
            instance, created = TestPendingData.objects.get_or_create(loan_id=loan_data)  # ✅ Unpack tuple
        
            serializer = TestPendingDataSerializer(instance, data=request.data, partial=True)
            if serializer.is_valid():
                instance = serializer.save()
                return Response(
                    {
                        "status": "success",
                        "message": "Pending test data created successfully",
                        "response_code": status.HTTP_201_CREATED,
                        "data": serializer.data,
                    },
                    status=status.HTTP_201_CREATED,
                )

            return Response(
                {
                    "status": "failed",
                    "message": "Validation failed",
                    "details": serializer.errors,
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred during pending test data creation.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        

class LoanListByCustomerID(generics.ListAPIView):
    """
    API to retrieve all loans for a specific customer ID.
    This is a pending test data retrieval API for testing purposes and may be removed later.
    """
    serializer_class = GoldLoanListByCustomerIDSerializer
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Retrieve all loans for a specific customer ID. This is a pending test data retrieval API for testing purposes and may be removed later.",
        manual_parameters=[
            openapi.Parameter(
                "pk",
                openapi.IN_PATH,
                description="Customer ID",
                type=openapi.TYPE_INTEGER,
                required=True,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success - returns list of loans for the customer",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Loans fetched successfully for the customer",
                        "response_code": 200,
                        "data": [
                            {
                                "id": 1,
                                "gold_loan_number": "GL-2026-1001",
                                "required_amount": "175000.00",
                                "approved_amount": "150000.00",
                                "customer_id": 27,
                                "customer": "Rahul Das",
                                # ... other fields ...
                            }
                        ],
                    }
                },
            ),
            404: "Customer not found or no loans for the customer",
        },
    )
    def get_queryset(self):
        customer_id = self.kwargs.get("pk")
        return GoldLoan.objects.filter(customer_id=customer_id).order_by("-created_at").prefetch_related("approval")



class LiveGoldLoanRate(generics.GenericAPIView):
    serializer_class = LiveGoldRateSerializer

    def get(self, request, *args, **kwargs):
        obj = LiveGoldRate.objects.filter(is_active=True).order_by('-created_at').first()

        if not obj:
            return Response(
                {
                    "status": False,
                    "message": "No active gold rate is configured. Please set an active rate from the admin panel.",
                    "data": None,
                    "response_code": 404,
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = self.get_serializer(obj)
        return Response(
            {
                "status": True,
                "message": "Success",
                "data": serializer.data,
                "response_code": 200,
            },
            status=status.HTTP_200_OK,
        )




class GoldLoanDetailitemRetrieveAPIView(generics.ListAPIView):
    """Standalone API to retrieve all Gold Loan Items for a specific loan."""

    serializer_class = GoldLoanItemSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        pk = self.kwargs.get("pk")
        return GoldLoanItem.objects.filter(pk=pk).prefetch_related("images")  # Prefetch images for efficiency

    @swagger_auto_schema(
        operation_description="Retrieve all items for a specific Gold Loan by loan ID.",
        manual_parameters=[
            openapi.Parameter(
                "pk",
                openapi.IN_PATH,
                description="ID of the Gold Loan item",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Success",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Items fetched successfully",
                        "response_code": 200,
                        "count": 1,
                        "data": [],
                    }
                },
            )
        },
    )
    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        serializer = self.get_serializer(queryset,many=True)
        return Response(
            {
                "status": "success",
                "message": f"Items for loan {self.kwargs.get('pk')} fetched successfully",
                "response_code": status.HTTP_200_OK,
                "count": queryset.count(),
                "data": serializer.data,
            }
        )



class GoldLoanItemDeleteAPIView(generics.DestroyAPIView):
    """
    Delete a Gold Loan Item along with its related images.
    """

    queryset = GoldLoanItem.objects.all()
    permission_classes = [IsAuthenticated]
    lookup_field = "pk"

    @swagger_auto_schema(
        operation_description="Delete a Gold Loan Item by ID along with its images.",
        manual_parameters=[
            openapi.Parameter(
                "pk",
                openapi.IN_PATH,
                description="ID of the Gold Loan Item delete",
                type=openapi.TYPE_INTEGER,
            )
        ],
        responses={
            200: openapi.Response(
                description="Item deleted successfully"
            )
        },
    )
    def destroy(self, request, *args, **kwargs):
        item = self.get_object()
        loan = item.loan  # capture before delete

        # Delete related image files from storage + DB rows
        for image in item.images.all():
            image.delete()

        item.delete()

        # ── Recalculate eligible amount now that this item is removed ──
        eligible_amount = calculate_eligible_amount(loan)

        return Response(
            {
                "status": "success",
                "message": "Gold Loan Item and related images deleted successfully",
                "response_code": status.HTTP_200_OK,
                "eligible_amount": str(eligible_amount) if eligible_amount is not None else None,
            },
            status=status.HTTP_200_OK,
        )


class GoldLoanTestRetrieveByItemView(generics.RetrieveAPIView):
    serializer_class = GoldLoanTestSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        try:
            item_id = self.kwargs.get("item_id")

            obj = GoldLoanTest.objects.filter(item_id=item_id).first()

            if not obj:
                raise Exception("Gold loan test not found for this item.")

            return obj
        
        except Exception as e:
            raise NotFound(str(e))

    def retrieve(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
            serializer = self.get_serializer(instance)

            return Response({
                "status": True,
                "message": "Gold loan test retrieved successfully.",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                "status": False,
                "message": str(e)
            }, status=status.HTTP_400_BAD_REQUEST)


class GoldLoanTestRetrieveUpdateByItemView(generics.RetrieveUpdateAPIView): #for update test
    serializer_class = GoldLoanTestSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        try:
            item_id = self.kwargs.get("item_id")

            obj = GoldLoanTest.objects.filter(item_id=item_id).first()

            if not obj:
                raise Exception("Gold loan test not found for this item.")

            return obj
        except Exception as e:
            raise NotFound(str(e))
    
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)

            instance = self.get_object()
            serializer = self.get_serializer(
                instance,
                data=request.data,
                partial=partial
            )

            serializer.is_valid(raise_exception=True)
            serializer.save()

            return Response({
                "status": True,
                "message": "Gold loan test updated successfully.",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({
                "status": False,
                "message": str(e)
            }, status=status.HTTP_400_BAD_REQUEST)


# ═══════════════════════════════════════════════════════════════════════════════
#  REPAYMENT MODULE VIEWS
# ═══════════════════════════════════════════════════════════════════════════════


class EMIScheduleAPIView(APIView):
    """
    GET /v1/get/repayment/schedule/<loan_id>/
    Returns the full EMI schedule for a loan with live interest recalculation.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Get the full EMI schedule for a loan.",
        responses={200: "EMI schedule list", 404: "Loan not found"},
    )
    def get(self, request, loan_id):
        try:
            loan = GoldLoan.objects.get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response(
                {"status": "failed", "message": f"Loan {loan_id} not found.", "response_code": 404},
                status=status.HTTP_404_NOT_FOUND,
            )

        installments = loan.installments.order_by("installment_number")
        serializer = GoldLoanInstallmentSerializer(installments, many=True)
        return Response(
            {
                "status": "success",
                "message": "EMI schedule fetched successfully",
                "response_code": 200,
                "data": serializer.data,
            },
            status=status.HTTP_200_OK,
        )



class RepaymentPostAPIView(APIView):
    """
    POST /v1/post/repayment/
    Record a customer payment. Runs full business logic atomically.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Record a loan repayment. Automatically:\n"
            "- Validates no same-day payment\n"
            "- Calculates interest based on overdue slab\n"
            "- Allocates: interest first → principal → overpayment reduces principal\n"
            "- Recalculates future EMIs if overpayment\n"
            "- Closes loan when fully paid"
        ),
        request_body=RepaymentCreateSerializer,
        responses={201: "Payment recorded", 400: "Validation error"},
    )
    def post(self, request):
        serializer = RepaymentCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"status": "failed", "message": "Validation failed", "details": serializer.errors, "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = serializer.validated_data
        try:
            loan = GoldLoan.objects.select_related("scheme_fkey", "charges", "approval").get(
                pk=data["loan"]
            )
        except GoldLoan.DoesNotExist:
            return Response(
                {"status": "failed", "message": f"Loan {data['loan']} not found.", "response_code": 404},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            repayment = repayment_engine.apply_repayment(
                loan=loan,
                payment_date=data["payment_date"],
                amount_paid=data["amount_paid"],
                payment_mode=data["payment_mode"],
                transaction_reference=data.get("transaction_reference"),
                remarks=data.get("remarks"),
                received_by=data.get("received_by"),
            )
        except ValueError as ve:
            return Response(
                {"status": "failed", "message": str(ve), "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {"status": "failed", "message": "An unexpected error occurred.", "details": str(e), "response_code": 500},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {
                "status": "success",
                "message": "Payment recorded successfully",
                "response_code": 201,
                "data": GoldLoanRepaymentSerializer(repayment).data,
            },
            status=status.HTTP_201_CREATED,
        )


class RepaymentHistoryAPIView(APIView):
    """
    GET /v1/get/repayment/history/<loan_id>/
    Returns all payment transactions with breakdown details.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, loan_id):
        try:
            loan = GoldLoan.objects.get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response(
                {"status": "failed", "message": f"Loan {loan_id} not found.", "response_code": 404},
                status=status.HTTP_404_NOT_FOUND,
            )

        repayments = loan.repayments.order_by("-payment_date")
        serializer = GoldLoanRepaymentSerializer(repayments, many=True)
        return Response(
            {
                "status": "success",
                "message": "Repayment history fetched",
                "response_code": 200,
                "data": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class RepaymentSummaryAPIView(APIView):
    """
    GET /v1/get/repayment/summary/<loan_id>/

    Branches on loan_type:
    - REGULAR (Bullet): returns all fields visible on the Bullet Payment UI screen
    - EMI              : returns the EMI header card fields
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Repayment summary for a loan. "
            "For REGULAR/Bullet loans returns full UI fields (loan info, outstanding, "
            "due interest, penal, paid breakdowns, payment history). "
            "Also includes branch closure data (original/closing branch, hold amount, paying amount)."
            "For EMI loans returns header card fields."
        ),
        responses={200: "Summary data", 404: "Loan not found"},
    )
    def get(self, request, loan_id):
        from django.db.models import Sum as DSum
        from datetime import date as date_cls
        from django.utils import timezone

        try:
            loan = GoldLoan.objects.select_related(
                "scheme_fkey", "charges", "approval", "closure"
            ).prefetch_related("installments", "repayments").get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response(
                {"status": "failed", "message": f"Loan {loan_id} not found.", "response_code": 404},
                status=status.HTTP_404_NOT_FOUND,
            )

        scheme             = loan.scheme_fkey
        loan_type          = scheme.loan_type if scheme else "REGULAR"          # raw — used for branching logic
        loan_type_display  = scheme.get_loan_type_display() if scheme else "Regular (Bullet)"  # human-readable

        try:
            loan_status   = loan.approval.loan_status
            approval_date = loan.approval.approval_date
        except Exception:
            loan_status   = "UNKNOWN"
            approval_date = None

        # ── Shared: payment history from GoldLoanRepayment ────────────────
        # repayments = loan.repayments.order_by("-payment_date")
        # payment_history = []
        # total_amount_paid_hist = Decimal("0.00")
        # last_payment_date      = None

        # for idx, rep in enumerate(repayments, start=1):
        #     receipt_no = f"RCP{rep.id:07d}"
        #     payment_history.append({
        #         "date":                rep.payment_date,
        #         "receipt_no":         receipt_no,
        #         "amount":             rep.amount_paid,
        #         "payment_mode":       rep.payment_mode,
        #         "type":               "Interest",        # For bullet always Interest type
        #         "remarks":            rep.remarks,
        #     })
        #     total_amount_paid_hist += Decimal(str(rep.amount_paid or 0))
        #     if last_payment_date is None:
        #         last_payment_date = rep.payment_date

        # payment_history_summary = {
        #     "total_payments_made": repayments.count(),
        #     "total_amount_paid":   total_amount_paid_hist,
        #     "last_payment_date":   last_payment_date,
        # }

        # ════════════════════════════════════════════════════════
        # Branch: REGULAR (Bullet) — Full UI response
        # ════════════════════════════════════════════════════════
        if loan_type == "REGULAR":
            today   = date_cls.today()
            preview = {}
            try:
                preview = repayment_engine.calculate_interest_preview(loan, today)
            except Exception:
                pass

            # ── Row 1: Loan Info ───────────────────────────────
            calc_days    = (scheme.calculation_days or 360) if scheme else 360
            base_slab    = None
            current_slab = None
            try:
                from adminapp.models import SchemeInterestSlab  # noqa
                snap = loan.slab_snapshots.filter(is_current=True).first()
                if snap:
                    current_slab = snap.slab
                else:
                    current_slab = preview.get("slab")
                base_slab = preview.get("slab")
            except Exception:
                pass

            interest_rate = (
                Decimal(str(current_slab.interest_rate)) if current_slab else Decimal("0.00")
            )
            # Penal rate: difference between current slab and base slab (0 if on-time)
            penal_rate = Decimal("0.00")

            # Loan duration display
            try:
                dur_val  = int(loan.duration_data)
                dur_unit = loan.duration or "MONTHS"
                loan_duration_display = f"{dur_val} {dur_unit.capitalize()}"
            except Exception:
                loan_duration_display = None

            # Interest days = actual days elapsed in current period
            interest_days = preview.get("period_days", 0)

            # ── Row 2: Outstanding / Due ───────────────────────
            outstanding_principal = loan.outstanding or Decimal("0.00")
            due_interest          = preview.get("interest_due", Decimal("0.00"))
            due_penal             = preview.get("penal_charge", Decimal("0.00"))
            total_due             = Decimal(str(outstanding_principal)) + Decimal(str(due_interest)) + Decimal(str(due_penal))

            # Paid breakdowns: derive from closed installments
            installments = loan.installments.filter(
                status=GoldLoanInstallment.Status.PAID
            )
            paid_principal = Decimal("0.00")
            paid_interest  = Decimal("0.00")
            paid_penal     = Decimal("0.00")
            paid_fine      = Decimal("0.00")

            # Total paid = sum of all GoldLoanRepayment.amount_paid
            total_paid = loan.repayments.aggregate(
                total=DSum("amount_paid")
            )["total"] or Decimal("0.00")

            # Derive paid interest from closed installment interest_amount records
            for inst in installments:
                paid_interest += Decimal(str(inst.interest_amount or 0))
                # Principal paid = total paid for that installment - interest
                p_paid = Decimal(str(inst.amount_paid or 0)) - Decimal(str(inst.interest_amount or 0))
                if p_paid > 0:
                    paid_principal += p_paid

            # Due Notice (overdue notice charge) — overdue_days × flat notice rate if any
            due_notice = Decimal("0.00")
            overdue_days = preview.get("overdue_days", 0)
            if overdue_days > 0:
                try:
                    # Future: can use a scheme-level "notice_charge_per_day" field
                    due_notice = Decimal("0.00")
                except Exception:
                    pass

            # Packet No — loan-level packet serial number
            packet_no = loan.packet_sl_number or None

            # ── Branch closure logic ──────────────────────────────────────────
            def _get_closing_branch_from_token(request):
                from goldloan.general.general_function import fetch_user_branch
                try:
                    auth_header = request.META.get("HTTP_AUTHORIZATION", "")
                    if auth_header.startswith("Bearer "):
                        token_str = auth_header.split(" ", 1)[1]
                        return fetch_user_branch(token_str)
                except Exception:
                    pass
                return None

            original_branch = loan.branch or ""
            closing_branch  = _get_closing_branch_from_token(request) or ""

            slab = preview.get("slab")

            # ── Completed days (start date → today) ───────────────────────
            completed_days = (today - approval_date).days if approval_date else None

            # ── Closure date-time (only when CLOSED / FINANCIALLY_CLOSED) ──
            is_closed_status = loan_status in ("CLOSED", "FINANCIALLY_CLOSED")
            closure     = getattr(loan, "closure", None)
            closure_date_time = None
            if is_closed_status and closure and closure.created_at:
                local_dt = timezone.localtime(closure.created_at)
                closure_date_time = local_dt.strftime("%d/%m/%Y %I:%M %p")

            return Response(
                {
                    "status": "success",
                    "message": "Repayment summary fetched",
                    "response_code": 200,
                    "data": {
                        # ── Loan Info ──────────────────────────────────────────────
                        "loan_no":               loan.gold_loan_number,
                        "loan_start_date":       approval_date.strftime("%d/%m/%Y") if approval_date else None,
                        "scheme_type":           scheme.name if scheme else None,
                        "payment_basis":         loan_type_display,
                        "loan_amount":           loan.approved_amount,
                        "loan_duration":         loan_duration_display,
                        "loan_status":           loan_status,
                        "loan_branch":           loan.branch or None,
                        "packet_no":             packet_no,

                        # ── Interest Calculation ───────────────────────────────────
                        "current_date":          today.strftime("%d/%m/%Y"),
                        "interest_days":         interest_days,
                        "completed_days":        completed_days,
                        "applicable_slab":       f"{slab.from_days} - {slab.to_days} Days" if slab else None,
                        "interest_rate":         f"{interest_rate}%",
                        "penal_rate":            f"{penal_rate}%",

                        # ── Due Summary ────────────────────────────────────────────
                        "outstanding_principle": outstanding_principal,
                        "due_interest":          due_interest,
                        "due_penal":             due_penal,
                        "due_notice":            due_notice,
                        "other_charges":         Decimal("0.00"),
                        "total_due":             total_due,
                        "final_closure_amount":  total_due,
                        "overdue_days":          overdue_days,

                        # ── Paid Breakdowns ────────────────────────────────────────
                        "paid_principle":        paid_principal,
                        "paid_interest":         paid_interest,
                        "paid_penal":            paid_penal,
                        "paid_fine":             paid_fine,
                        "total_paid":            total_paid,

                        # ── Closure Branch Info ────────────────────────────────────
                        "original_branch":       original_branch,
                        "closing_branch":        closing_branch,
                        "closure_date_time":     closure_date_time,

                        # ── Payment History ────────────────────────────────────────
                        # "payment_history":         payment_history,
                        # "payment_history_summary": payment_history_summary,
                    },
                },
                status=status.HTTP_200_OK,
            )

        # ════════════════════════════════════════════════════════
        # Branch: EMI — Header card response (unchanged)
        # ════════════════════════════════════════════════════════
        installments = loan.installments.all()

        outstanding_balance = (
            installments.exclude(status=GoldLoanInstallment.Status.PAID)
            .aggregate(total=DSum("balance_due"))["total"]
            or 0
        )
        paid_so_far = (
            installments.aggregate(total=DSum("amount_paid"))["total"] or 0
        )
        next_installment = (
            installments.filter(
                status__in=[
                    GoldLoanInstallment.Status.PENDING,
                    GoldLoanInstallment.Status.PARTIAL,
                    GoldLoanInstallment.Status.OVERDUE,
                ]
            )
            .order_by("installment_number")
            .first()
        )

        # ── Completed days (start date → today) ───────────────────────
        today_emi      = date_cls.today()
        completed_days = (today_emi - approval_date).days if approval_date else None

        return Response(
            {
                "status": "success",
                "message": "Repayment summary fetched",
                "response_code": 200,
                "data": {
                    "loan_account_number":    loan.gold_loan_number,
                    "loan_status":            loan_status,
                    "completed_days":         completed_days,
                    "outstanding_balance":    outstanding_balance,
                    "paid_so_far":            paid_so_far,
                    "next_emi_amount":        next_installment.balance_due if next_installment else 0,
                    "next_emi_due_date":      next_installment.due_date if next_installment else None,
                    "next_emi_status":        next_installment.status if next_installment else None,
                    "next_installment_number": next_installment.installment_number if next_installment else None,
                    "closure_date_time":      closure_date_time,
                    # Payment history shared
                    # "payment_history":        payment_history,
                    # "payment_history_summary": payment_history_summary,
                },
            },
            status=status.HTTP_200_OK,
        )


class LoanRepaymentListAPIView(APIView):
    """
    GET /v1/get/repayment/loans/

    Serves the Repayment landing page — both EMI and Bullet tabs.

    Tab switching:
        ?loan_type=EMI      -> EMI Payment tab
        ?loan_type=REGULAR  -> Bullet Payment tab
        (omit)              -> returns both

    Search (all optional, applied together with AND):
        ?customer_code=<code>   -> matches customer_id (user_code from Customer module)
        ?customer_name=<name>   -> matches customer name
        ?loan_number=<gl>       -> matches gold_loan_number

    Other filters:
        ?branch=<name>          -> filter by branch

    EMI tab columns:    Customer ID, Customer Name, Loan Number, Outstanding, Next Payment, Due Date, Branch
    Bullet tab columns: Customer ID, Customer Name, Loan Number, Loan Amount, Interest, Outstanding, Branch
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Repayment landing page list. Use ?loan_type=EMI for EMI tab, "
            "?loan_type=REGULAR for Bullet tab. Search using customer_code, "
            "customer_name, or loan_number independently."
        ),
        manual_parameters=[
            openapi.Parameter('loan_type',      openapi.IN_QUERY, description="EMI or REGULAR", type=openapi.TYPE_STRING, enum=["EMI","REGULAR"]),
            openapi.Parameter('branch',         openapi.IN_QUERY, description="Filter by branch name", type=openapi.TYPE_STRING),
            openapi.Parameter('customer_code',  openapi.IN_QUERY, description="Customer code (user_code from Customer module)", type=openapi.TYPE_STRING),
            openapi.Parameter('customer_name',  openapi.IN_QUERY, description="Customer name (partial match)", type=openapi.TYPE_STRING),
            openapi.Parameter('gold_loan_number',openapi.IN_QUERY, description="GL number (partial match)", type=openapi.TYPE_STRING),
            openapi.Parameter('customer_mobile',openapi.IN_QUERY, description="customer mobile (partial match)", type=openapi.TYPE_STRING),
        ],
        responses={200: "List of active loans for repayment"},
    )
    def get(self, request, *args, **kwargs):
        try:
            qs = (
                GoldLoan.objects
                .select_related('approval', 'scheme_fkey', 'closure')
                .prefetch_related('installments')
                .filter(
                    approval__loan_status__in=[
                        GoldLoanApproval.LoanStatus.ACTIVE,
                        GoldLoanApproval.LoanStatus.OVERDUE,
                    ],
                    installments__isnull=False,
                )
                .distinct()
                .order_by('-id')
            )

            # ── Tab filter ────────────────────────────────────────
            loan_type = request.query_params.get('loan_type')
            if loan_type:
                qs = qs.filter(scheme_fkey__loan_type=loan_type.upper())

            # ── Other filters ─────────────────────────────────────
            branch = request.query_params.get('branch')
            if branch:
                qs = qs.filter(branch__iexact=branch)

            # ── Search (each param is independent) ───────────────
            customer_code = request.query_params.get('customer_code')
            customer_name = request.query_params.get('customer_name')
            loan_number   = request.query_params.get('gold_loan_number')
            customer_mobile   = request.query_params.get('customer_mobile')

            if customer_code:
                qs = qs.filter(customer_code__icontains=customer_code)
            if customer_name:
                qs = qs.filter(customer__icontains=customer_name)
            if loan_number:
                qs = qs.filter(gold_loan_number__icontains=loan_number)
            if customer_mobile:
                qs = qs.filter(customer_mobile__icontains=customer_mobile)

            result = []
            today  = timezone.now().date()

            for serial_no, loan in enumerate(qs, start=1):
                scheme     = loan.scheme_fkey
                lt         = scheme.loan_type if scheme else "REGULAR"           # raw — for branching logic
                lt_display = scheme.get_loan_type_display() if scheme else "Regular (Bullet)"  # human-readable

                try:
                    loan_status   = loan.approval.loan_status
                    approval_date = loan.approval.approval_date
                except Exception:
                    loan_status   = None
                    approval_date = None

                # ── Next unpaid installment ───────────────────────
                next_inst = (
                    loan.installments.filter(
                        status__in=[
                            GoldLoanInstallment.Status.PENDING,
                            GoldLoanInstallment.Status.PARTIAL,
                            GoldLoanInstallment.Status.OVERDUE,
                        ]
                    )
                    .order_by('installment_number')
                    .first()
                )

                overdue_days = 0
                if next_inst and today > next_inst.due_date:
                    overdue_days = (today - next_inst.due_date).days

                # ── EMI-specific fields ───────────────────────────
                _closure = getattr(loan, 'closure', None)
                _closure_pending = bool(_closure and not _closure.is_confirmed)

                if lt == "EMI":
                    row = {
                        "sl_no":                        serial_no,
                        "loan_id":                      loan.id,
                        "loan_type":                    lt_display,
                        "customer_id":                  loan.customer_id,
                        "customer_code":                loan.customer_code,
                        "customer_name":                loan.customer,
                        "loan_number":                  loan.gold_loan_number,
                        "outstanding":                  loan.outstanding,
                        "next_payment":                 next_inst.balance_due if next_inst else None,
                        "due_date":                     next_inst.due_date if next_inst else None,
                        "emi_status":                   next_inst.status if next_inst else None,
                        "overdue_days":                 overdue_days,
                        "branch":                       loan.branch,
                        "loan_status":                  loan_status.title() if loan_status else None,
                        "approval_date":                approval_date,
                        "installment_id":               next_inst.id if next_inst else None,
                        "closure_pending_confirmation": _closure_pending,
                        "closure_id":                   _closure.id if _closure else None,
                    }

                else:
                    # ── Bullet: calculate live interest ──────────
                    from decimal import Decimal
                    live_interest = None
                    if next_inst and scheme:
                        try:
                            from . import repayment_engine
                            preview      = repayment_engine.calculate_interest_preview(loan, today)
                            live_interest = preview.get("interest_due")
                        except Exception:
                            live_interest = next_inst.interest_amount

                    # ── Bullet due_date: 30 days rolling period (internal DB due_date) ──
                    bullet_due_date = next_inst.due_date if next_inst else None


                    # ── Final closure amount (same as total_due in RepaymentSummaryAPIView) ──
                    final_closure_amount = None
                    if preview:
                        outstanding_principal = Decimal(str(loan.outstanding or 0))
                        due_interest_val      = Decimal(str(preview.get("interest_due") or 0))
                        due_penal_val         = Decimal(str(preview.get("penal_charge") or 0))
                        final_closure_amount  = outstanding_principal + due_interest_val + due_penal_val

                    row = {
                        "sl_no":                serial_no,
                        "loan_id":              loan.id,
                        "loan_type":            lt_display,
                        "customer_id":          loan.customer_id,
                        "customer_code":        loan.customer_code,
                        "customer_name":        loan.customer,
                        "loan_number":          loan.gold_loan_number,
                        "loan_amount":          loan.approved_amount,    # Loan Amount column
                        "interest":             live_interest,           # Live calculated interest
                        "outstanding":          loan.outstanding,
                        "final_closure_amount": final_closure_amount,    # outstanding + interest + penal
                        "branch":               loan.branch,
                        "loan_status":          loan_status.title() if loan_status else None,
                        "loan_date":            loan.loan_date.strftime("%d/%m/%Y") if loan.loan_date else None,
                        "approval_date":        approval_date.strftime("%d/%m/%Y") if approval_date else None,
                        "due_date":             bullet_due_date.strftime("%d/%m/%Y") if bullet_due_date else None,
                        "installment_id":       next_inst.id if next_inst else None,
                        "closure_pending_confirmation": _closure_pending,
                        "closure_id":                   _closure.id if _closure else None,
                    }

                result.append(row)

            return Response(
                {
                    "status":        "success",
                    "message":       "Repayment list fetched successfully",
                    "response_code": 200,
                    "count":         len(result),
                    "data":          result,
                },
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            return Response(
                {
                    "status":        "failed",
                    "message":       "An unexpected error occurred.",
                    "details":       str(e),
                    "response_code": 500,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )



# -----------------------------------------------------------------------------
#  SchemeType CRUD Views
# -----------------------------------------------------------------------------
from .serializers import SchemeTypeSerializer, SchemeTypeCreateSerializer, SchemeTypeDetailSerializer


class SchemeTypeListCreateAPIView(APIView):
    """
    GET  /v1/scheme/list/         - List all scheme types with nested slabs
    POST /v1/scheme/create/       - Create a new scheme type (with optional slabs)
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="List all scheme types with their interest/duration slabs.",
        manual_parameters=[
            openapi.Parameter('loan_type', openapi.IN_QUERY,
                              description="Filter by loan_type: REGULAR or EMI",
                              type=openapi.TYPE_STRING),
        ],
        responses={200: "List of scheme types"},
    )
    def get(self, request, *args, **kwargs):
        try:
            qs = SchemeType.objects.prefetch_related('interest_slabs').order_by('id')
            loan_type = request.query_params.get('loan_type')
            if loan_type:
                qs = qs.filter(loan_type=loan_type.upper())

            serializer = SchemeTypeSerializer(qs, many=True)
            return Response(
                {
                    "status": "success",
                    "message": "Scheme types fetched successfully",
                    "response_code": 200,
                    "count": qs.count(),
                    "data": serializer.data,
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"status": "failed", "message": "An unexpected error occurred.", "details": str(e), "response_code": 500},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @swagger_auto_schema(
        operation_description=(
            "Create a new scheme type. Optionally include 'interest_slabs' array "
            "to create slabs in the same request.\n\n"
            "For REGULAR (Bullet) loans: slabs define overdue-day brackets (from_days/to_days = overdue days).\n"
            "For EMI loans: slabs define loan duration brackets (from_days/to_days = loan duration in months)."
        ),
        request_body=SchemeTypeCreateSerializer,
        responses={201: SchemeTypeSerializer, 400: "Validation error"},
    )
    def post(self, request, *args, **kwargs):
        try:
            serializer = SchemeTypeCreateSerializer(data=request.data)
            if not serializer.is_valid():
                return Response(
                    {
                        "status": "failed",
                        "message": "Validation failed",
                        "details": serializer.errors,
                        "response_code": 400,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            scheme = serializer.save()
            return Response(
                {
                    "status": "success",
                    "message": "Scheme type created successfully",
                    "response_code": 201,
                    "data": SchemeTypeSerializer(scheme).data,
                },
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"status": "failed", "message": "An unexpected error occurred.", "details": str(e), "response_code": 500},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class SchemeTypeRetrieveUpdateAPIView(APIView):
    """
    GET   /v1/scheme/<pk>/   - Retrieve a single scheme with slabs
    PATCH /v1/scheme/<pk>/   - Update scheme fields and/or replace slabs
    """
    permission_classes = [IsAuthenticated]

    def _get_scheme(self, pk):
        try:
            return SchemeType.objects.prefetch_related('interest_slabs').get(pk=pk)
        except SchemeType.DoesNotExist:
            return None

    @swagger_auto_schema(
        operation_description="Get a single scheme type with all its interest/duration slabs.",
        responses={200: SchemeTypeSerializer, 404: "Not found"},
    )
    def get(self, request, pk, *args, **kwargs):
        scheme = self._get_scheme(pk)
        if not scheme:
            return Response(
                {"status": "failed", "message": f"Scheme {pk} not found.", "response_code": 404},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            {
                "status": "success",
                "message": "Scheme type fetched successfully",
                "response_code": 200,
                "data": SchemeTypeSerializer(scheme).data,
            },
            status=status.HTTP_200_OK,
        )

    @swagger_auto_schema(
        operation_description=(
            "Update a scheme type. If 'interest_slabs' is included, all existing slabs "
            "for this scheme are replaced with the provided list."
        ),
        request_body=SchemeTypeCreateSerializer,
        responses={200: SchemeTypeSerializer, 400: "Validation error", 404: "Not found"},
    )
    def patch(self, request, pk, *args, **kwargs):
        scheme = self._get_scheme(pk)
        if not scheme:
            return Response(
                {"status": "failed", "message": f"Scheme {pk} not found.", "response_code": 404},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            serializer = SchemeTypeCreateSerializer(scheme, data=request.data, partial=True)
            if not serializer.is_valid():
                return Response(
                    {
                        "status": "failed",
                        "message": "Validation failed",
                        "details": serializer.errors,
                        "response_code": 400,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            scheme = serializer.save()
            return Response(
                {
                    "status": "success",
                    "message": "Scheme type updated successfully",
                    "response_code": 200,
                    "data": SchemeTypeSerializer(scheme).data,
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"status": "failed", "message": "An unexpected error occurred.", "details": str(e), "response_code": 500},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )




class NomineeCreateAPIView(generics.CreateAPIView):

    serializer_class = NomineeSerializer

    @swagger_auto_schema(
        operation_description="""
        Create or update nominee details.

        - If `id` is provided → nominee will be updated.
        - If `id` is not provided → new nominee will be created.
        """,
        request_body=NomineeSerializer,
        responses={
            201: openapi.Response(
                description="Nominee created successfully."
            ),
            200: openapi.Response(
                description="Nominee updated successfully."
            ),
            404: openapi.Response(
                description="Nominee not found."
            ),
            500: openapi.Response(
                description="Internal server error."
            ),
        },
    )

    def post(self, request, *args, **kwargs):
        # nominee_id = request.data.get("id")
        loan = request.data.get("loan")
       

        try:
            with transaction.atomic():
                loan = GoldLoan.objects.filter(id=loan).prefetch_related('gl_nominee').first()
                if not loan:
                    return Response(
                        {
                            "status": "failed",
                            "message": "loan not found.",
                            "response_code": 404,
                        },
                        status=status.HTTP_404_NOT_FOUND,
                    )
                
                nominee = loan.gl_nominee.first()

                if nominee:
                    serializer = self.get_serializer(
                        nominee,
                        data=request.data,
                        partial=True
                    )

                    serializer.is_valid(raise_exception=True)
                    serializer.save()

                    return Response(
                        {
                            "status": "success",
                            "message": "Nominee updated successfully.",
                            "response_code": 200,
                            "data": serializer.data,
                        },
                        status=status.HTTP_200_OK,
                    )
                
                # CREATE
                serializer = self.get_serializer(data=request.data)
                serializer.is_valid(raise_exception=True)
                serializer.save()

                gold_loan = GoldLoanApproval.objects.filter(loan=loan).first()
                if gold_loan:
                    gold_loan.approval_status = gold_loan.ApprovalStatus.APPROVAL_REQUESTED
                    gold_loan.save()

            
                return Response(
                    {
                        "status": "success",
                        "message": "Nominee created successfully.",
                        "response_code": 201,
                        "data": serializer.data,
                    },
                    status=status.HTTP_201_CREATED,
                )

        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "Operation failed.",
                    "details": str(e),
                    "response_code": 500,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class NomineeDocumentReadAPIView(generics.RetrieveAPIView):

    serializer_class = NomineeSerializer

    @swagger_auto_schema(
        operation_description="Get nominee document details by customer ID",
        manual_parameters=[
            openapi.Parameter(
                'customer_id',
                openapi.IN_QUERY,
                description="Customer ID",
                type=openapi.TYPE_INTEGER,
                required=True
            ),
        ],
        responses={
            200: NomineeSerializer,
            404: "Nominee not found",
        }
    )

    def retrieve(self, request, *args, **kwargs):

        loan_id = request.query_params.get(
            "loan_id"
        )

        nominee = Nominee.objects.filter(
            loan_id=loan_id
        ).first()

        if not nominee:

            return Response(
                {
                    "status": "failed",
                    "message": "Nominee not found.",
                    "response_code": 404,
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = self.get_serializer(
            nominee
        )

        return Response(
            {
                "status": "success",
                "message": "Nominee fetched successfully.",
                "response_code": 200,
                "data": serializer.data,
            },
            status=status.HTTP_200_OK,
        )
    
class SchemeTypeDetailAPIView(generics.RetrieveAPIView):
    """
    GET /v1/scheme/detail/<scheme_id>/

    Returns the complete scheme data (all fields, all charges for a single SchemeType 
    identified by its primary key.
    """
    serializer_class = SchemeTypeDetailSerializer
    permission_classes = [IsAuthenticated]
    queryset = SchemeType.objects.all()
    lookup_url_kwarg = "scheme_id"

    @swagger_auto_schema(
        operation_description=(
            "Fetch all scheme details and charges for a selected SchemeType. "
            "Call this endpoint when a user picks a scheme from the dropdown on "
            "the Gold Loan creation page to pre-fill charge fields and display. "
        ),
        manual_parameters=[
            openapi.Parameter(
                "scheme_id",
                openapi.IN_PATH,
                description="Primary key (ID) of the SchemeType to fetch.",
                type=openapi.TYPE_INTEGER,
                required=True,
            )
        ],
        responses={
            200: openapi.Response(
                description="Scheme details fetched successfully",
                examples={
                    "application/json": {
                        "status": "success",
                        "message": "Scheme details fetched successfully",
                        "response_code": 200,
                        "data": {
                            "duration": 180,
                            "payment_basis": ["BULLET"]
                        }
                    }
                },
            ),
            404: openapi.Response(
                description="Scheme not found",
                examples={
                    "application/json": {
                        "status": "failed",
                        "message": "Scheme with ID 99 not found.",
                        "response_code": 404,
                    }
                },
            ),
            400: openapi.Response(
                description="Scheme is blocked",
                examples={
                    "application/json": {
                        "status": "failed",
                        "message": "Scheme 'AGRI GOLD LOAN' is currently blocked and cannot be used for new loans.",
                        "response_code": 400,
                    }
                },
            ),
        },
    )
    def get(self, request, *args, **kwargs):
        try:
            scheme = self.get_object()
        except Http404:
            return Response(
                {
                    "status": "failed",
                    "message": f"Scheme with ID {kwargs.get(self.lookup_url_kwarg)} not found.",
                    "response_code": status.HTTP_404_NOT_FOUND,
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": "An unexpected error occurred while fetching scheme details.",
                    "details": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        if scheme.is_blocked:
            return Response(
                {
                    "status": "failed",
                    "message": (
                        f"Scheme '{scheme.name}' is currently blocked and cannot be used for new loans."
                    ),
                    "response_code": status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = self.get_serializer(scheme)
        return Response(
            {
                "status": "success",
                "message": "Scheme details fetched successfully",
                "response_code": status.HTTP_200_OK,
                "data": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


# ─────────────────────────────────────────────────────────────────────────────
#  Loan Closure
# ─────────────────────────────────────────────────────────────────────────────

CLOSURE_HOLD_AMOUNT = Decimal("1000.00")  # ₹1000 withheld for inter-branch closure


class LoanClosureAPIView(APIView):
    """
    POST /v1/post/loan/closure/

    Business rules:
    - Same branch  → pay full final_closure_amount → status = CLOSED
    - Diff branch  → pay (final_closure_amount - ₹1000) → status = FINANCIALLY_CLOSED
    - Validation: Cash ≥ ₹2,00,000 must be via bank transfer
    - Duplicate closure (already CLOSED/FINANCIALLY_CLOSED) is rejected
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Process loan closure. Determines same-branch or different-branch based on "
            "original loan branch vs logged-in user's branch. "
            "Same branch → CLOSED, Different branch → FINANCIALLY_CLOSED with ₹1000 hold."
        ),
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            required=["loan", "payment_mode", "payment_date","closing_branch","is_same_branch"],
            properties={
                "loan":                  openapi.Schema(type=openapi.TYPE_INTEGER, description="Loan ID"),
                "payment_mode":          openapi.Schema(type=openapi.TYPE_STRING, enum=["CASH", "BANK_TRANSFER", "UPI", "CARD"]),
                "payment_date":          openapi.Schema(type=openapi.TYPE_STRING, format="date", description="YYYY-MM-DD"),
                "transaction_reference": openapi.Schema(type=openapi.TYPE_STRING),
                "remarks":               openapi.Schema(type=openapi.TYPE_STRING),
                "received_by":           openapi.Schema(type=openapi.TYPE_STRING),
                "closing_branch":        openapi.Schema(type=openapi.TYPE_STRING, description="Override closing branch (optional; defaults to user's branch from Customer Service)"),
                "is_same_branch":        openapi.Schema(type=openapi.TYPE_BOOLEAN), 
            },
        ),
        responses={200: "Closure processed", 400: "Validation error", 404: "Loan not found"},
    )
    def post(self, request):
        from datetime import date as date_cls
        from .models import GoldLoanClosure

        data = request.data

        # ── Resolve loan ──────────────────────────────────────────────────
        loan_id = data.get("loan")
        try:
            loan = GoldLoan.objects.select_related(
                "scheme_fkey", "approval"
            ).prefetch_related("installments", "repayments").get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response(
                {"status": "failed", "message": f"Loan {loan_id} not found.", "response_code": 404},
                status=status.HTTP_404_NOT_FOUND,
            )

        # ── Check loan is active / overdue ────────────────────────────────
        try:
            loan_status = loan.approval.loan_status
        except Exception:
            loan_status = None

        if loan_status not in ["ACTIVE", "OVERDUE"]:
            return Response(
                {
                    "status": "failed",
                    "message": f"Loan cannot be closed. Current status: {loan_status}",
                    "response_code": 400,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Check not already closed / already pending confirmation ──────
        existing_closure = None
        try:
            existing_closure = loan.closure
        except Exception:
            pass

        if existing_closure:
            if existing_closure.is_confirmed:
                return Response(
                    {"status": "failed", "message": "This loan is already closed.", "response_code": 400},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            else:
                return Response(
                    {
                        "status": "failed",
                        "message": "A closure has already been initiated for this loan and is pending confirmation.",
                        "response_code": 400,
                        "data": {
                            "closure_id":   existing_closure.id,
                            "loan_id":      loan.id,
                            "loan_number":  loan.gold_loan_number,
                        }
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # ── Payment mode validation ───────────────────────────────────────
        payment_mode = data.get("payment_mode", "").upper()
        valid_modes  = [c[0] for c in GoldLoanClosure.PaymentMode.choices]
        if payment_mode not in valid_modes:
            return Response(
                {"status": "failed", "message": f"Invalid payment_mode '{payment_mode}'. Valid: {valid_modes}", "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Payment date ──────────────────────────────────────────────────
        payment_date_raw = data.get("payment_date")
        try:
            from datetime import datetime
            if isinstance(payment_date_raw, str):
                payment_date = datetime.strptime(payment_date_raw, "%Y-%m-%d").date()
            else:
                payment_date = payment_date_raw or date_cls.today()
        except Exception:
            return Response(
                {"status": "failed", "message": "Invalid payment_date. Use YYYY-MM-DD.", "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Compute final closure amount (live interest at payment_date) ──
        preview = {}
        try:
            preview = repayment_engine.calculate_interest_preview(loan, payment_date)
        except Exception:
            pass

        outstanding_principal = Decimal(str(loan.outstanding or 0))
        due_interest          = Decimal(str(preview.get("interest_due") or 0))
        due_penal             = Decimal(str(preview.get("penal_charge") or 0))
        final_closure_amount  = outstanding_principal + due_interest + due_penal

        # ── Branch comparison ─────────────────────────────────────────────
        original_branch = (loan.branch or "").strip()
        closing_branch  = (data.get("closing_branch") or "").strip()

        # Parse boolean from request
        is_same_branch_raw = data.get("is_same_branch")
        if isinstance(is_same_branch_raw, str):
            is_same_branch = is_same_branch_raw.lower() in ("true", "1", "yes")
        elif isinstance(is_same_branch_raw, bool):
            is_same_branch = is_same_branch_raw
        else:
            return Response(
                {"status": "failed", "message": "Invalid value in is_same_branch", "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if is_same_branch:
            hold_amount  = Decimal("0.00")
            amount_to_pay = final_closure_amount
            closure_type  = GoldLoanClosure.ClosureType.SAME_BRANCH
            closure_type_label = closure_type.label
            new_loan_status = GoldLoanApproval.LoanStatus.CLOSED
        else:
            hold_amount   = CLOSURE_HOLD_AMOUNT
            amount_to_pay = final_closure_amount - hold_amount
            closure_type  = GoldLoanClosure.ClosureType.DIFFERENT_BRANCH
            closure_type_label = closure_type.label
            new_loan_status = GoldLoanApproval.LoanStatus.FINANCIALLY_CLOSED

        # ── Cash ≥ ₹2L must be bank transfer ─────────────────────────────
        if payment_mode == "CASH" and amount_to_pay >= Decimal("200000"):
            return Response(
                {"status": "failed", "message": "Cash payments of ₹2,00,000 or above must be made via bank transfer.", "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Atomic closure transaction (INITIATE) ───────────────────────
        try:
            with transaction.atomic():
                # Generate receipt number
                last_closure = GoldLoanClosure.objects.order_by("id").last()
                next_id = (last_closure.id + 1) if last_closure else 1
                receipt_number = f"CLR{next_id:07d}"
                while GoldLoanClosure.objects.filter(receipt_number=receipt_number).exists():
                    next_id += 1
                    receipt_number = f"CLR{next_id:07d}"

                # 1. Record closure record (is_confirmed=False — finalize API will confirm)
                closure = GoldLoanClosure.objects.create(
                    loan=loan,
                    closure_type=closure_type,
                    original_branch=original_branch,
                    closing_branch=closing_branch,
                    final_closure_amount=final_closure_amount,
                    hold_amount=hold_amount,
                    amount_paid=amount_to_pay,
                    payment_mode=payment_mode,
                    payment_date=payment_date,
                    transaction_reference=data.get("transaction_reference"),
                    remarks=data.get("remarks"),
                    received_by=data.get("received_by"),
                    receipt_number=receipt_number,
                    is_confirmed=False,
                )

                # 2. Apply repayment immediately:
                #    - marks all installments as PAID
                #    - adds a GoldLoanRepayment entry for full audit trail
                repayment_engine.apply_repayment(
                    loan=loan,
                    amount_paid=amount_to_pay,
                    payment_date=payment_date,
                    payment_mode=payment_mode,
                    transaction_reference=data.get("transaction_reference"),
                    remarks=f"[CLOSURE] {data.get('remarks') or ''}".strip(),
                    received_by=data.get("received_by"),
                )

                # 3. Zero out outstanding principal on the GoldLoan record.
                #    (loan_status is intentionally left as ACTIVE here —
                #     the finalize API will switch it to CLOSED/FINANCIALLY_CLOSED
                #     once the customer confirms on the closure confirmation page.)
                loan.outstanding = Decimal("0.00")
                loan.save(update_fields=["outstanding"])

            return Response(
                {
                    "status":          "success",
                    "message":         "Closure initiated successfully. Please confirm to finalize.",
                    "response_code":   200,
                    "data": {
                        "loan_id":               loan.id,
                        "gold_loan_number":      loan.gold_loan_number,
                        "closure_type":          closure_type_label,
                        "original_branch":       original_branch,
                        "closing_branch":        closing_branch,
                        "final_closure_amount":  final_closure_amount,
                        "hold_amount":           hold_amount,
                        "amount_paid":           amount_to_pay,
                        "loan_status":           loan.approval.loan_status,
                        "payment_date":          payment_date.strftime("%d/%m/%Y"),
                        "closure_id":            closure.id,
                        "receipt_number":        closure.receipt_number,
                    },
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"status": "failed", "message": str(e), "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )


# ─────────────────────────────────────────────────────────────────────────────
#  Collect Hold Amount  (FINANCIALLY_CLOSED → CLOSED)
# ─────────────────────────────────────────────────────────────────────────────

class CollectHoldAmountAPIView(APIView):
    """
    POST /v1/post/loan/closure/collect-hold/

    Step for DIFFERENT_BRANCH closures.
    When a loan is FINANCIALLY_CLOSED the original branch holds ₹1000.
    This API collects that hold amount, generates a receipt, and
    transitions the loan status from FINANCIALLY_CLOSED → CLOSED so that
    the pledge (gold) can be released.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Collect the hold amount for a FINANCIALLY_CLOSED (different-branch) loan. "
            "Transitions the loan to CLOSED and returns a payment receipt."
        ),
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            required=["loan_id", "payment_mode", "payment_date"],
            properties={
                "loan_id":               openapi.Schema(type=openapi.TYPE_INTEGER, description="Gold loan ID"),
                "payment_mode":          openapi.Schema(type=openapi.TYPE_STRING,  description="CASH | BANK_TRANSFER | UPI | CARD"),
                "payment_date":          openapi.Schema(type=openapi.TYPE_STRING,  description="Date of payment (YYYY-MM-DD)"),
                "transaction_reference": openapi.Schema(type=openapi.TYPE_STRING,  description="Reference / UTR number (optional)"),
                "received_by":           openapi.Schema(type=openapi.TYPE_STRING,  description="Staff name collecting the amount (optional)"),
                "remarks":               openapi.Schema(type=openapi.TYPE_STRING,  description="Optional remarks"),
            },
        ),
        responses={
            200: openapi.Response("Hold amount collected, loan is now CLOSED."),
            400: openapi.Response("Validation error"),
            404: openapi.Response("Loan not found"),
        },
    )
    def post(self, request):
        data        = request.data
        loan_id     = data.get("loan_id")
        payment_mode = data.get("payment_mode")
        payment_date_str = data.get("payment_date")

        # ── Validate required fields ──────────────────────────────────────────
        if not loan_id:
            return Response({"status": "failed", "message": "loan_id is required.", "response_code": 400}, status=400)
        if not payment_mode:
            return Response({"status": "failed", "message": "payment_mode is required.", "response_code": 400}, status=400)
        if not payment_date_str:
            return Response({"status": "failed", "message": "payment_date is required.", "response_code": 400}, status=400)

        allowed_modes = [c[0] for c in GoldLoanClosure.PaymentMode.choices]
        if payment_mode not in allowed_modes:
            return Response(
                {"status": "failed", "message": f"Invalid payment_mode. Allowed: {', '.join(allowed_modes)}", "response_code": 400},
                status=400,
            )

        try:
            from datetime import date as date_type
            payment_date = date_type.fromisoformat(payment_date_str)
        except (ValueError, TypeError):
            return Response({"status": "failed", "message": "Invalid payment_date format. Use YYYY-MM-DD.", "response_code": 400}, status=400)

        # ── Fetch loan ────────────────────────────────────────────────────────
        try:
            loan = GoldLoan.objects.select_related("approval", "closure").get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response({"status": "failed", "message": "Loan not found.", "response_code": 404}, status=404)

        # ── Status guard ──────────────────────────────────────────────────────
        try:
            loan_status = loan.approval.loan_status
        except Exception:
            loan_status = None

        if loan_status != "FINANCIALLY_CLOSED":
            return Response(
                {
                    "status":        "failed",
                    "message":       f"Only FINANCIALLY_CLOSED loans can collect a hold amount. Current status: {loan_status}",
                    "response_code": 400,
                },
                status=400,
            )

        # ── Fetch closure & hold amount ───────────────────────────────────────
        try:
            closure = loan.closure
        except Exception:
            return Response({"status": "failed", "message": "Closure record not found for this loan.", "response_code": 400}, status=400)

        hold_amount = closure.hold_amount or Decimal("0.00")
        if hold_amount <= Decimal("0.00"):
            return Response(
                {"status": "failed", "message": "No hold amount pending for this loan.", "response_code": 400},
                status=400,
            )

        # ── Generate hold receipt number ──────────────────────────────────────
        from django.db import transaction as db_transaction
        try:
            with db_transaction.atomic():
                last = GoldLoanClosure.objects.order_by("id").last()
                next_id = (last.id + 1) if last else 1
                receipt_number = f"RCP{next_id:07d}"
                while GoldLoanClosure.objects.filter(receipt_number=receipt_number).exists():
                    next_id += 1
                    receipt_number = f"RCP{next_id:07d}"

                # ── Record hold collection on the closure ─────────────────────
                closure.hold_amount          = Decimal("0.00")
                closure.amount_paid          = closure.final_closure_amount   # now fully paid
                closure.payment_mode         = payment_mode
                closure.payment_date         = payment_date
                closure.transaction_reference = data.get("transaction_reference") or closure.transaction_reference
                closure.received_by          = data.get("received_by") or closure.received_by
                closure.remarks              = data.get("remarks") or closure.remarks
                closure.receipt_number       = receipt_number
                closure.save(update_fields=[
                    "hold_amount", "amount_paid", "payment_mode", "payment_date",
                    "transaction_reference", "received_by", "remarks", "receipt_number",
                ])

                # ── Transition loan status FINANCIALLY_CLOSED → CLOSED ────────
                loan.approval.loan_status = GoldLoanApproval.LoanStatus.CLOSED
                loan.approval.save(update_fields=["loan_status"])

        except Exception as e:
            return Response({"status": "failed", "message": str(e), "response_code": 400}, status=400)

        # ── Return payment receipt (matches Figma modal) ──────────────────────
        return Response(
            {
                "status":        "success",
                "message":       "Hold amount collected successfully. Loan is now CLOSED.",
                "response_code": 200,
                "data": {
                    "receipt_number":       receipt_number,
                    "loan_number":          loan.gold_loan_number,
                    "customer_name":        loan.customer or "",
                    "final_closure_amount": closure.final_closure_amount,
                    "paid_amount":          hold_amount,
                    "balance_amount":       Decimal("0.00"),
                    "payment_mode":         payment_mode,
                    "payment_date":         payment_date.strftime("%d-%b-%Y"),
                    "original_loan_branch": closure.original_branch,
                    "closing_branch":       closure.closing_branch,
                    "loan_status":          "CLOSED",
                },
            },
            status=200,
        )


# ─────────────────────────────────────────────────────────────────────────────
#  Pledge Release
# ─────────────────────────────────────────────────────────────────────────────

class PledgeReleasePreviewAPIView(APIView):
    """
    GET /v1/get/loan/pledge-release/preview/<loan_id>/

    If the loan is FINANCIALLY_CLOSED, it returns the outstanding balance (₹1000)
    so the UI can prompt the user to pay it before releasing the pledge.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Fetch pledge release preview details. Shows outstanding balance for FINANCIALLY_CLOSED loans.",
        responses={200: "Preview data", 404: "Loan not found"}
    )
    def get(self, request, loan_id):
        try:
            loan = GoldLoan.objects.select_related("approval").get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response({"status": "failed", "message": "Loan not found.", "response_code": 404}, status=404)

        try:
            loan_status = loan.approval.loan_status
        except Exception:
            loan_status = None

        if loan_status not in ["CLOSED", "FINANCIALLY_CLOSED"]:
            return Response(
                {"status": "failed", "message": f"Loan must be CLOSED or FINANCIALLY_CLOSED to release pledge. Current status: {loan_status}", "response_code": 400},
                status=400
            )

        # Get Pledge Release record if it exists
        try:
            pledge = loan.pledge_release
            pledge_status = pledge.status
        except Exception:
            # Dynamically determine the pending status based on loan closure type
            if loan_status == "FINANCIALLY_CLOSED":
                pledge_status = "PENDING_AT_ORIGINAL_BRANCH"
            else:
                pledge_status = "PENDING"

        # If FINANCIALLY_CLOSED, there's usually a ₹1000 balance left
        outstanding_balance = Decimal(str(loan.outstanding or 0))
        
        # Original and closing branches
        original_branch = loan.branch or ""
        try:
            closed_branch = loan.closure.closing_branch if hasattr(loan, 'closure') else original_branch
        except Exception:
            closed_branch = original_branch

        data = {
            "loan_id": loan.id,
            "loan_number": loan.gold_loan_number,
            "customer_name": loan.customer,
            "packet_serial_number": loan.packet_sl_number,
            "original_loan_branch": original_branch,
            "closed_branch": closed_branch,
            "loan_status": loan_status,
            "pledge_release_status": pledge_status,
            "outstanding_balance": outstanding_balance,
        }

        return Response(
            {"status": "success", "message": "Pledge release preview fetched.", "response_code": 200, "data": data},
            status=200
        )


class PledgeReleaseAPIView(APIView):
    """
    POST /v1/post/loan/pledge-release/

    Records the physical release of the gold items.
    Requires loan status to be exactly CLOSED (meaning any hold amounts are fully paid).
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Release the gold pledge. Fails if loan is not fully CLOSED.",
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            required=["loan_id", "id_proof_verified", "gold_packet_verified"],
            properties={
                "loan_id": openapi.Schema(type=openapi.TYPE_INTEGER),
                "id_proof_verified": openapi.Schema(type=openapi.TYPE_BOOLEAN),
                "customer_signature_taken": openapi.Schema(type=openapi.TYPE_BOOLEAN),
                "gold_packet_verified": openapi.Schema(type=openapi.TYPE_BOOLEAN),
                "release_remarks": openapi.Schema(type=openapi.TYPE_STRING),
                "released_by": openapi.Schema(type=openapi.TYPE_STRING),
            }
        ),
        responses={200: "Successfully released", 400: "Validation error"}
    )
    def post(self, request):
        data = request.data
        loan_id = data.get("loan_id")

        try:
            loan = GoldLoan.objects.select_related("approval").get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response({"status": "failed", "message": "Loan not found.", "response_code": 404}, status=404)

        try:
            loan_status = loan.approval.loan_status
        except Exception:
            loan_status = None

        if loan_status != "CLOSED":
            return Response(
                {"status": "failed", "message": f"Loan must be fully CLOSED to release pledge. Current status: {loan_status}. Please collect the hold amount first.", "response_code": 400},
                status=400
            )

        try:
            pledge = loan.pledge_release
            if pledge.status == "RELEASED":
                return Response({"status": "failed", "message": "Pledge is already released.", "response_code": 400}, status=400)
        except Exception:
            from .models import GoldLoanPledgeRelease
            pledge = GoldLoanPledgeRelease(loan=loan)

        # Grab user branch for audit
        from goldloan.general.general_function import fetch_user_branch
        try:
            auth_header = request.META.get("HTTP_AUTHORIZATION", "")
            if auth_header.startswith("Bearer "):
                token_str = auth_header.split(" ", 1)[1]
                release_branch = fetch_user_branch(token_str)
            else:
                release_branch = ""
        except Exception:
            release_branch = ""

        from django.utils import timezone

        pledge.id_proof_verified = data.get("id_proof_verified", False)
        pledge.customer_signature_taken = data.get("customer_signature_taken", False)
        pledge.gold_packet_verified = data.get("gold_packet_verified", False)
        pledge.release_remarks = data.get("release_remarks", "")

        from .models import GoldLoanPledgeRelease
        pledge.status = GoldLoanPledgeRelease.Status.RELEASED
        pledge.release_date = timezone.now()
        pledge.release_branch = release_branch
        pledge.released_by = data.get("released_by")

        pledge.save()

        response_data = {
            "loan_number": loan.gold_loan_number,
            "pledged_release_status": pledge.status,
            "released_by": pledge.released_by,
            "release_branch": pledge.release_branch,
            "release_date": pledge.release_date.strftime("%d-%m-%Y, %I:%M %p"),
        }

        return Response(
            {"status": "success", "message": "Gold Released Successfully", "response_code": 200, "data": response_data},
            status=200
        )


class PledgeReleaseSummaryAPIView(APIView):
    """
    GET /v1/get/loan/pledge-release/summary/<loan_id>/
    Returns the comprehensive JSON required to render the final 'Gold Release Details' screen.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Fetch comprehensive summary details of a released gold loan.",
        responses={200: "Summary data", 404: "Loan not found"}
    )
    def get(self, request, loan_id):
        try:
            loan = GoldLoan.objects.select_related(
                "approval", "scheme_fkey", "closure", "pledge_release"
            ).prefetch_related("items", "repayments", "installments").get(pk=loan_id)
        except GoldLoan.DoesNotExist:
            return Response({"status": "failed", "message": "Loan not found.", "response_code": 404}, status=404)

        approval = getattr(loan, "approval", None)
        scheme   = loan.scheme_fkey
        closure  = getattr(loan, "closure", None)
        pledge   = getattr(loan, "pledge_release", None)

        # ── 1. Loan Details ──────────────────────────────────────────
        loan_details = {
            "gold_loan_no":          loan.gold_loan_number,
            "loan_date":             approval.approval_date.strftime("%d/%m/%Y") if approval and approval.approval_date else None,
            "scheme_type":           scheme.name if scheme else None,
            "payment_basis":         scheme.get_loan_type_display() if scheme else None,
            "duration":              f"{loan.duration_data} Days" if loan.duration_data else None,
            "approved_loan_amount":  float(loan.approved_amount) if loan.approved_amount is not None else 0.0,
            "packet_serial_number":  loan.packet_sl_number,
            "loan_status":           approval.get_loan_status_display() if approval else None,
        }

        # ── 2. Interest Calculation Details ──────────────────────────
        # Determine the reference close date:
        # Use closure.payment_date when the loan is CLOSED / FINANCIALLY_CLOSED,
        # otherwise fall back to today (for preview on active loans).
        loan_status_val = approval.loan_status if approval else None
        is_closed       = loan_status_val in ("FINANCIALLY_CLOSED", "CLOSED")

        if is_closed and closure and closure.payment_date:
            close_date = closure.payment_date          # already a date object
        else:
            close_date = timezone.now().date()
        
        # ── Completed days: direct date arithmetic (approval_date → close_date) ──
        loan_start_date = approval.approval_date if approval and approval.approval_date else None
        if loan_start_date:
            completed_days = (close_date - loan_start_date).days
        else:
            completed_days = 0

        from .repayment_engine import calculate_interest_preview

        slab          = None
        interest_rate = 0
        interest_due  = 0.0
        penal_charge  = 0.0
        try:
            # Temporarily mark loan as ACTIVE so calculate_interest_preview
            # doesn't short-circuit on closed/financially-closed loans.
            original_status = approval.loan_status if approval else None
            if original_status in ("FINANCIALLY_CLOSED", "CLOSED") and approval:
                approval.loan_status = "ACTIVE"

            preview = calculate_interest_preview(loan, close_date)

            if approval and original_status:
                approval.loan_status = original_status

            slab          = preview.get("slab")
            interest_rate = slab.interest_rate if slab else 0
            interest_due  = float(preview.get("interest_due", 0))
            penal_charge  = float(preview.get("penal_charge", 0))
        except Exception:
            pass
        # ── Penal rate: from the active SchemeInterestSlab at closure time ──
        # For closed loans the preview returns slab=None (no pending installments),
        # so fall back to the last LoanActiveSlabSnapshot to get the correct slab.
        if slab:
            penal_rate = slab.penal_rate
        else:
            last_snapshot = loan.slab_snapshots.order_by("-activated_on").first()
            if last_snapshot and last_snapshot.slab:
                penal_rate = last_snapshot.slab.penal_rate
            elif scheme:
                # Final fallback: base slab of the scheme
                base_slab = scheme.interest_slabs.order_by("slab_number").first()
                penal_rate = base_slab.penal_rate if base_slab else 0
            else:
                penal_rate = 0

        interest_calculation_details = {
            "current_date":    timezone.now().date().strftime("%d/%m/%Y"),
            "completed_days":  f"{completed_days} Days",
            "applicable_slab": f"{slab.from_days}-{slab.to_days} Days" if slab else "0 Days",
            "interest_rate":   f"{interest_rate}%",
            "penal_rate":      f"{penal_rate}%",
        }

        # ── 3. Closure Payment Details ────────────────────────────────
        # This section reads directly from GoldLoanClosure (the closure event),
        # NOT from the rolling repayment table.
        # same-branch: paid_amount = final_closure_amount, hold = 0
        # diff-branch: paid_amount = final_closure_amount - 1000, hold = 1000
        is_different_branch = closure and closure.closure_type == "DIFFERENT_BRANCH"
        closure_payment_details = None
        if closure:
            # interest_amount and penal_amount are summed directly from the
            # GoldLoanInstallment records — each installment stores these
            # separately, so this gives the exact split regardless of what
            # else is bundled into final_closure_amount.
            _installments     = list(loan.installments.all())
            _principal        = float(loan.approved_amount or 0)
            _final            = float(closure.final_closure_amount or 0)
            _total_interest   = round(sum(float(i.interest_amount or 0) for i in _installments), 2)
            _total_penal      = round(sum(float(i.penal_amount   or 0) for i in _installments), 2)

            closure_payment_details = {
                "closure_receipt_no":                  closure.receipt_number,
                "loan_amount":                         _principal,
                "interest_amount":                     _total_interest,
                "penal_amount":                        _total_penal,
                "notice_fee":                          0.0,
                "other_charges":                       0.0,
                "final_closure_amount":                _final,
                "paid_amount":                         float(closure.amount_paid or 0),
                "balance_amount":                      float(closure.hold_amount or 0),
                "payment_mode":                        closure.payment_mode,
                "payment_date":                        closure.payment_date.strftime("%d/%m/%Y") if closure.payment_date else None,
                "original_branch_release_hold_amount": float(closure.hold_amount or 0),
            }

        # ── 4. Gold Pledge Details ───────────────────────────────────
        items = list(loan.items.all())
        total_gross = sum(i.gross_weight for i in items if i.gross_weight)
        total_stone = sum(i.stone_weight for i in items if i.stone_weight)
        total_less  = sum(i.less_weight  for i in items if i.less_weight)
        total_net   = sum(i.net_weight   for i in items if i.net_weight)

        gold_pledge_details = {
            "total_items":        len(items),
            "total_gross_weight": f"{total_gross} gm",
            "total_stone_weight": f"{total_stone} gm",
            "total_less_weight":  f"{total_less} gm",
            "total_net_weight":   f"{total_net} gm",
        }

        # ── 5. Item Details ──────────────────────────────────────────
        item_details = []
        for idx, item in enumerate(items, start=1):
            item_details.append({
                "sl_no":        idx,
                "item_name":    item.item_name,
                "gold_type":    item.gold_type or "22K",
                "gross_weight": f"{item.gross_weight} gms",
                "stone_weight": f"{item.stone_weight} gms",
                "less_weight":  f"{item.less_weight} gms",
                "net_weight":   f"{item.net_weight} gms",
                "remarks":      getattr(item, "remarks", "Verified"),
            })

        # ── 6. Release Verification Details ──────────────────────────
        release_verification_details = {
            "id_proof_verified":        "Yes" if pledge and pledge.id_proof_verified else "No",
            "customer_signature_taken": "Yes" if pledge and pledge.customer_signature_taken else "No",
            "gold_packet_verified":     "Yes" if pledge and pledge.gold_packet_verified else "No",
            "release_remarks":          pledge.release_remarks if pledge else "",
        }

        # ── 7. Loan Close Details ────────────────────────────────────
        loan_close_details = {
            "loan_closed_status":                  "Financially Closed" if closure and closure.closure_type == "DIFFERENT_BRANCH" else "Closed",
            "closed_by":                           getattr(closure, "received_by", "") if closure else "",
            "closed_date_time":                    closure.created_at.strftime("%d-%b-%Y, %I:%M %p") if closure else "",
            "closed_branch":                       getattr(closure, "closing_branch", "") if closure else "",
            "original_loan_branch":                getattr(closure, "original_branch", "") if closure else "",
            "original_branch_release_hold_amount": float(closure.hold_amount or 0) if closure else 0.0,
        }

        # ── 8. Loan Release Details ──────────────────────────────────
        loan_release_details = {
            "pledge_release_status": pledge.get_status_display() if pledge else "Pending",
            "released_by":           pledge.released_by if pledge else "",
            "release_date_time":     pledge.release_date.strftime("%d-%b-%Y, %I:%M %p") if pledge and pledge.release_date else "",
            "release_branch":        pledge.release_branch if pledge else "",
        }

        # ── 9. Release Payment Details (only for different-branch) ────────
        # This is the ₹1000 hold amount repayment made at the original branch.
        # It is recorded as a GoldLoanRepayment entry (the last repayment).
        release_payment_details = None
        if is_different_branch:
            hold_repayment = loan.repayments.order_by("-created_at").first()
            if hold_repayment:
                release_payment_details = {
                    "closure_receipt_no":   hold_repayment.transaction_reference,
                    "final_closure_amount": float(closure.final_closure_amount or 0),
                    "paid_amount":          float(hold_repayment.amount_paid or 0),
                    "balance_amount":       0.0,
                    "payment_mode":         hold_repayment.payment_mode,
                    "payment_date":         hold_repayment.payment_date.strftime("%d/%m/%Y") if hold_repayment.payment_date else None,
                }

        data = {
            "loan_details":                  loan_details,
            "interest_calculation_details":  interest_calculation_details,
            "closure_payment_details":       closure_payment_details,
            "gold_pledge_details":           gold_pledge_details,
            "item_details":                  item_details,
            "release_verification_details":  release_verification_details,
            "loan_close_details":            loan_close_details,
            "loan_release_details":          loan_release_details,
            "release_payment_details":       release_payment_details,
        }

        return Response(
            {"status": "success", "message": "Pledge release summary fetched.", "response_code": 200, "data": data},
            status=200
        )


# ─────────────────────────────────────────────────────────────────────────────
#  Gold Closure List
# ─────────────────────────────────────────────────────────────────────────────

class GoldClosureListAPIView(APIView):
    """
    GET /v1/get/loan/closure/list/

    Returns a list of closed/financially-closed loans filtered by pledge status.

    Search (all optional, applied with AND)
    ────────────────────────────────────────
        ?customer_id=<code>    – matches loan.customer_id
        ?customer_name=<name>  – partial match on loan.customer
        ?mobile_number=<num>   – matches loan.customer_mobile
        ?loan_number=<gl>      – partial match on loan.gold_loan_number
        ?branch=<name>         – filter by original loan branch
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Gold Closure List. Use ?pledge_status=PENDING_AT_ORIGINAL_BRANCH for "
            "loans pending pledge release, or ?pledge_status=RELEASED for already "
            "released loans. Supports search by customer_id, customer_name, "
            "mobile_number, and loan_number."
        ),
        manual_parameters=[
            openapi.Parameter(
                'pledge_status', openapi.IN_QUERY,
                description="PENDING_AT_ORIGINAL_BRANCH or RELEASED",
                type=openapi.TYPE_STRING,
                required=True,
                enum=["PENDING_AT_ORIGINAL_BRANCH", "RELEASED"],
            ),
            openapi.Parameter('customer_id',    openapi.IN_QUERY, description="Customer code",            type=openapi.TYPE_STRING),
            openapi.Parameter('customer_name',  openapi.IN_QUERY, description="Customer name (partial)",  type=openapi.TYPE_STRING),
            openapi.Parameter('mobile_number',  openapi.IN_QUERY, description="Customer mobile number",   type=openapi.TYPE_STRING),
            openapi.Parameter('loan_number',    openapi.IN_QUERY, description="Gold loan number (partial)", type=openapi.TYPE_STRING),
            openapi.Parameter('branch',         openapi.IN_QUERY, description="Original loan branch",     type=openapi.TYPE_STRING),
        ],
        responses={200: "List of closure loans", 400: "Missing or invalid pledge_status"},
    )
    def get(self, request, *args, **kwargs):
        from .models import GoldLoanPledgeRelease

        pledge_status_param = request.query_params.get("pledge_status", "").strip().upper()

        VALID_STATUSES = {
            "PENDING_AT_ORIGINAL_BRANCH": GoldLoanPledgeRelease.Status.PENDING_AT_ORIGINAL_BRANCH,
            "RELEASED":                   GoldLoanPledgeRelease.Status.RELEASED,
        }

        if pledge_status_param not in VALID_STATUSES:
            return Response(
                {
                    "status":        "failed",
                    "message":       "pledge_status is required and must be PENDING_AT_ORIGINAL_BRANCH or RELEASED.",
                    "response_code": 400,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # ── Base queryset ──────────────────────────────────────────
            # For PENDING_AT_ORIGINAL_BRANCH: loans that are FINANCIALLY_CLOSED
            # and either have a pledge_release record with that status, OR have no
            # pledge_release record yet (implicitly pending at original branch).
            # For RELEASED: loans that have a pledge_release with status=RELEASED.

            if pledge_status_param == "PENDING_AT_ORIGINAL_BRANCH":
                # Loans that are financially closed and NOT yet released
                qs = (
                    GoldLoan.objects
                    .select_related("approval", "closure", "pledge_release")
                    .filter(
                        approval__loan_status=GoldLoanApproval.LoanStatus.FINANCIALLY_CLOSED,
                    )
                    .exclude(
                        pledge_release__status=GoldLoanPledgeRelease.Status.RELEASED
                    )
                    .order_by("-id")
                )
            else:
                # RELEASED
                qs = (
                    GoldLoan.objects
                    .select_related("approval", "closure", "pledge_release")
                    .filter(
                        pledge_release__status=GoldLoanPledgeRelease.Status.RELEASED,
                    )
                    .order_by("-id")
                )

            # ── Search filters ─────────────────────────────────────────
            customer_id   = request.query_params.get("customer_id")
            customer_name = request.query_params.get("customer_name")
            mobile_number = request.query_params.get("mobile_number")
            loan_number   = request.query_params.get("loan_number")
            branch        = request.query_params.get("branch")
            
            if customer_id:
                qs = qs.filter(customer_code__icontains=customer_id)
            if customer_name:
                qs = qs.filter(customer__icontains=customer_name)
            if mobile_number:
                qs = qs.filter(customer_mobile__icontains=mobile_number)
            if loan_number:
                qs = qs.filter(gold_loan_number__icontains=loan_number)
            if branch:
                qs = qs.filter(branch__iexact=branch)

            # ── Build result ───────────────────────────────────────────
            result = []

            for serial_no, loan in enumerate(qs, start=1):
                approval = getattr(loan, "approval", None)
                closure  = getattr(loan, "closure",  None)
                pledge   = getattr(loan, "pledge_release", None)

                loan_status   = approval.loan_status   if approval else None
                approval_date = approval.approval_date if approval else None

                # Determine the effective pledge status label
                if pledge:
                    pledge_status_label = pledge.get_status_display()
                    pledge_status_value = pledge.status
                    release_branch      = pledge.release_branch or ""
                    release_date        = pledge.release_date.strftime("%d/%m/%Y") if pledge.release_date else None
                    released_by         = pledge.released_by or ""
                else:
                    pledge_status_label = "Release Pending at Original Branch"
                    pledge_status_value = "PENDING_AT_ORIGINAL_BRANCH"
                    release_branch      = ""
                    release_date        = None
                    released_by         = ""

                # Closure branch info
                original_branch = closure.original_branch if closure else (loan.branch or "")
                closing_branch  = closure.closing_branch  if closure else ""
                closure_type    = closure.closure_type    if closure else None

                row = {
                    "sl_no":           serial_no,
                    "loan_id":         loan.id,
                    "loan_number":     loan.gold_loan_number,
                    "customer_id":     loan.customer_id,
                    "customer_code":     loan.customer_code,
                    "customer_name":   loan.customer,
                    "mobile_number":   loan.customer_mobile,
                    "loan_amount":     float(loan.approved_amount) if loan.approved_amount else None,
                    "loan_date":       approval_date.strftime("%d/%m/%Y") if approval_date else None,
                    "loan_status":     loan_status,
                    "closure_type":    closure_type,
                    "closed_branch":   closing_branch,
                    "original_branch": original_branch,
                    "pledge_status":         pledge_status_value,
                    "pledge_status_display": pledge_status_label,
                    # Released-only fields (None when pending)
                    "released_branch": release_branch if pledge_status_value == "RELEASED" else None,
                    "release_date":    release_date   if pledge_status_value == "RELEASED" else None,
                    "released_by":     released_by    if pledge_status_value == "RELEASED" else None,
                }

                result.append(row)

            return Response(
                {
                    "status":        "success",
                    "message":       "Gold closure list fetched successfully",
                    "response_code": 200,
                    "pledge_status": pledge_status_param,
                    "count":         len(result),
                    "data":          result,
                },
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            return Response(
                {
                    "status":        "failed",
                    "message":       "An unexpected error occurred.",
                    "details":       str(e),
                    "response_code": 500,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# -----------------------------------------------------------------------------
#  Admin Bank Accounts Dropdown
# -----------------------------------------------------------------------------

class AdminBankAccountListAPIView(APIView):
    """
    GET /v1/get/admin/bank-accounts/

    Returns the list of admin bank accounts available for loan disbursement.
    Used to populate the Disbursement Account dropdown on the Charges tab
    when payment_mode = BANK.

    NOTE: Currently returns dummy/hardcoded values.
          Replace with a real AdminBankAccount model query when available.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description=(
            "Fetch admin bank accounts for the disbursement account dropdown. "
            "Shown on the Charges tab when Payment Mode = Bank."
        ),
        responses={200: "List of bank accounts"},
    )
    def get(self, request, *args, **kwargs):
        from adminapp.models import BankAccount
        from adminapp.serializers import BankAccountSerializer
        qs = BankAccount.objects.filter(is_active=True).order_by('bank_name', 'account_name')
        data = BankAccountSerializer(qs, many=True).data
        return Response(
            {
                "status":        "success",
                "message":       "Bank accounts fetched successfully",
                "response_code": 200,
                "count":         len(data),
                "data":          data,
            },
            status=status.HTTP_200_OK,
        )


class LoanClosureConfirmPageAPIView(APIView):
    """
    GET /v1/get/loan/closure/confirm/<loan_id>/
    
    Returns data needed for the Loan Closure Confirmation preview page.
    Requires that an unconfirmed GoldLoanClosure already exists.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Get data for Loan Closure Confirmation page",
        responses={200: "Preview data", 404: "Loan or closure not found"},
    )
    def get(self, request, loan_id):
        from .models import GoldLoanClosure
        
        try:
            loan = GoldLoan.objects.select_related("scheme_fkey", "approval", "closure").get(pk=loan_id)
            closure = loan.closure
        except GoldLoan.DoesNotExist:
            return Response({"status": "failed", "message": "Loan not found.", "response_code": 404}, status=status.HTTP_404_NOT_FOUND)
        except GoldLoanClosure.DoesNotExist:
            return Response({"status": "failed", "message": "No pending closure found for this loan.", "response_code": 404}, status=status.HTTP_404_NOT_FOUND)

        if closure.is_confirmed:
            return Response({"status": "failed", "message": "Closure is already confirmed.", "response_code": 400}, status=status.HTTP_400_BAD_REQUEST)

        scheme = loan.scheme_fkey
        
        # Loan details
        try:
            approval_date = loan.approval.approval_date
            loan_status = loan.approval.get_loan_status_display()
        except Exception:
            approval_date = None
            loan_status = None

        try:
            dur_val  = int(loan.duration_data)
            dur_unit = loan.duration or "MONTHS"
            loan_duration_display = f"{dur_val} {dur_unit.capitalize()}"
        except Exception:
            loan_duration_display = None

        # ── Step 1: try live calculation (normal flow — finalize not yet called) ──
        preview = {}
        try:
            preview = repayment_engine.calculate_interest_preview(loan, closure.payment_date)
        except Exception:
            pass

        outstanding_principal = loan.outstanding or Decimal("0.00")
        due_interest = Decimal(str(preview.get("interest_due") or "0.00"))
        due_penal    = Decimal(str(preview.get("penal_charge") or "0.00"))

        # ── Step 2: fallback — derive from installments + closure.final_closure_amount ──
        # Used when engine returns zeros (e.g. installments already marked PAID)
        if due_interest == Decimal("0.00") and due_penal == Decimal("0.00") and closure.final_closure_amount > outstanding_principal:
            from .models import GoldLoanInstallment
            # Sum penal_amount from all pending / overdue installments
            pending_statuses = [
                GoldLoanInstallment.Status.PENDING,
                GoldLoanInstallment.Status.PARTIAL,
                GoldLoanInstallment.Status.OVERDUE,
            ]
            pending_penal = loan.installments.filter(
                status__in=pending_statuses
            ).aggregate(total=Sum("penal_amount"))["total"] or Decimal("0.00")

            # Also check repayments for penal already charged in prior collections
            from django.db.models import Sum as DjSum
            prior_penal = loan.repayments.aggregate(
                total=DjSum("penal_charge_collected")
            )["total"] or Decimal("0.00")

            due_penal = Decimal(str(pending_penal))
            # interest = total_closure - principal - penal  (back-calculate from stored total)
            due_interest = max(
                Decimal("0.00"),
                closure.final_closure_amount - outstanding_principal - due_penal
            )


        return Response(
            {
                "status": "success",
                "message": "Closure confirmation data fetched",
                "response_code": 200,
                "data": {
                    "loan_details": {
                        "gold_loan_number": loan.gold_loan_number,
                        "loan_start_date": approval_date.strftime("%d/%m/%Y") if approval_date else None,
                        "scheme_type": scheme.name if scheme else None,
                        "payment_basis": scheme.get_loan_type_display() if scheme else "Regular (Bullet)",
                        "loan_duration": loan_duration_display,
                        "approved_amount": loan.approved_amount,
                        "packet_serial_number": loan.packet_sl_number,
                        "loan_status": loan_status,
                        "loan_branch": loan.branch,
                    },
                    "loan_closing_details": {
                        "loan_amount": outstanding_principal,
                        "interest_amount": due_interest,
                        "penal_amount": due_penal,
                        "notice_fee": Decimal("0.00"),
                        "other_charges": Decimal("0.00"),
                        "final_closure_amount": closure.final_closure_amount,
                    },
                    "payment_details": {
                        "paid_amount": closure.amount_paid,
                        "balance_amount": closure.hold_amount,
                        "payment_mode": closure.get_payment_mode_display(),
                        "payment_status": "Completed",
                        "closing_branch": closure.closing_branch,
                        "original_loan_branch": closure.original_branch,
                        "same_branch_closure": "Yes" if closure.closure_type == "SAME_BRANCH" else "No",
                    }
                }
            },
            status=status.HTTP_200_OK,
        )

class LoanClosureFinalizeAPIView(APIView):
    """
    POST /v1/post/loan/closure/finalize/
    
    Finalizes a pending closure by calling the repayment engine and updating the loan status.
    """
    permission_classes = [IsAuthenticated]

    @swagger_auto_schema(
        operation_description="Finalizes the loan closure and updates the loan status.",
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            required=["loan_id"],
            properties={
                "loan_id": openapi.Schema(type=openapi.TYPE_INTEGER, description="Loan ID"),
            },
        ),
        responses={200: "Closure finalized", 400: "Validation error", 404: "Loan not found"},
    )
    def post(self, request):
        from .models import GoldLoanClosure
        loan_id = request.data.get("loan_id")
        
        if not loan_id:
            return Response({"status": "failed", "message": "loan_id is required", "response_code": 400}, status=status.HTTP_400_BAD_REQUEST)

        try:
            loan = GoldLoan.objects.select_related("approval", "closure").get(pk=loan_id)
            closure = loan.closure
        except GoldLoan.DoesNotExist:
            return Response({"status": "failed", "message": "Loan not found.", "response_code": 404}, status=status.HTTP_404_NOT_FOUND)
        except getattr(GoldLoanClosure, "DoesNotExist", Exception):
            return Response({"status": "failed", "message": "No pending closure found for this loan.", "response_code": 404}, status=status.HTTP_404_NOT_FOUND)

        if closure.is_confirmed:
            return Response({"status": "failed", "message": "Closure is already finalized.", "response_code": 400}, status=status.HTTP_400_BAD_REQUEST)

        # Ensure correct final status
        new_loan_status = (
            GoldLoanApproval.LoanStatus.CLOSED 
            if closure.closure_type == GoldLoanClosure.ClosureType.SAME_BRANCH 
            else GoldLoanApproval.LoanStatus.FINANCIALLY_CLOSED
        )

        try:
            with transaction.atomic():
                # 1. Transition loan status → CLOSED or FINANCIALLY_CLOSED
                #    (apply_repayment was already called at the INITIATE step)
                loan.approval.loan_status = new_loan_status
                loan.approval.save(update_fields=["loan_status"])

                # 2. Confirm the closure record
                closure.is_confirmed = True
                closure.save(update_fields=["is_confirmed"])

                # 3. Handle Pledge Release status
                from .models import GoldLoanPledgeRelease
                pledge_status_enum = (
                    GoldLoanPledgeRelease.Status.PENDING
                    if new_loan_status == GoldLoanApproval.LoanStatus.CLOSED
                    else GoldLoanPledgeRelease.Status.PENDING_AT_ORIGINAL_BRANCH
                )
                pledge, created = GoldLoanPledgeRelease.objects.get_or_create(
                    loan=loan,
                    defaults={'status': pledge_status_enum}
                )
                if not created and pledge.status != GoldLoanPledgeRelease.Status.RELEASED:
                    pledge.status = pledge_status_enum
                    pledge.save(update_fields=['status'])

            from django.utils import timezone
            local_dt = timezone.localtime(closure.created_at)

            return Response(
                {
                    "status": "success",
                    "message": "Loan closure finalized successfully.",
                    "response_code": 200,
                    "data": {
                        "loan_number":          loan.gold_loan_number,
                        "customer_name":        loan.customer or "",
                        "total_due_amount":     Decimal("0.00"),
                        "paid_amount":          closure.amount_paid,
                        "loan_status":          loan.approval.get_loan_status_display(),
                        "closed_by":            request.user.username if request.user else "Admin",
                        "original_loan_branch": closure.original_branch,
                        "closed_branch":        closure.closing_branch,
                        "closure_date_time":    local_dt.strftime("%d/%m/%Y %I:%M %p"),
                        "pledge_status":        pledge.get_status_display(),
                        "receipt_number":       closure.receipt_number,
                    }
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"status": "failed", "message": str(e), "response_code": 400},
                status=status.HTTP_400_BAD_REQUEST,
            )


class GlbasedPl(APIView):
    serializer_class = GLBasedPlSerialzer

    @swagger_auto_schema(
        operation_summary="Get Gold Loan Details for Personal Loan",
        operation_description="Fetch Gold Loan details by customer ID.",
        manual_parameters=[
            openapi.Parameter(
                'customer_id',
                openapi.IN_QUERY,
                description='Customer ID',
                type=openapi.TYPE_STRING,
                required=True
            )
        ],
        responses={
            200: GLBasedPlSerialzer,
            404: openapi.Response(
                description="Customer ID not found or Gold Loan not found."
            ),
        }
    )
    def get(self, request, *args, **kwargs):
        try:
            customer_id = request.query_params.get("customer_id")

            if not customer_id:
                return Response(
                    {
                        "status": "failed",
                        "message": "Customer ID is required.",
                        "response_code": status.HTTP_404_NOT_FOUND,
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )

            gl = GoldLoan.objects.filter(customer_id=customer_id).first()
            # print("gl",gl)
            if not gl:
                return Response(
                    {
                        "status": "failed",
                        "message": "Gold Loan not found.",
                        "response_code": status.HTTP_404_NOT_FOUND,
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )
            approval = GoldLoanApproval.objects.filter(loan=gl).first()
            # print("approval",approval)
            if not gl:
                    return Response(
                        {
                            "status": "failed",
                            "message": "Approval not found.",
                            "response_code": status.HTTP_404_NOT_FOUND,
                        },
                        status=status.HTTP_404_NOT_FOUND,
                    )
            serializer = self.serializer_class(approval)
            # print("serializer",serializer)
            return Response(serializer.data, status=status.HTTP_200_OK) 
        except Exception as e:
            return Response(
                {
                    "status": "failed",
                    "message": str(e),
                    "response_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )