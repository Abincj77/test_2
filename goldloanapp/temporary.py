from .views import *
from .models import *
from .serializers import *
from rest_framework.parsers import MultiPartParser, FormParser


class GoldLoanChargesPostAPIViewV2(generics.CreateAPIView):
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
            serializer = self.get_serializer(data=request.data)
            if serializer.is_valid():
                instance = serializer.save()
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





