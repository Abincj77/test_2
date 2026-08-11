
import requests
from django.conf import settings

def send_sms(phone_number, otp):
    """
    Purpose: Send OTP to customer
    """
    
    return True

def fetch_customer_mobile(customer_id):
    try:
        url = f"{settings.CUSTOMER_SERVICE_URL}/api/customer/customers/{customer_id}/get?fields=phone_number,country_code"

        response = requests.get(
            url,
            params={"fields": "phone_number,country_code"},
            headers={
                "X-SERVICE-KEY": settings.CUSTOMER_SERVICE_API_KEY
            },
            timeout=5
        )

        if response.ok:
            data = response.json()

            phone = data.get("phone_number")
            code = data.get("country_code") or ""

            if phone:
                return phone
                # return f"{code}{phone}".replace(" ", "")

    except requests.RequestException as e:
        print("Customer API error:", e)

    return None


def fetch_user_branch(access_token_str):
    """
    Fetch the branch name of the currently logged-in user directly from the JWT token.
    This avoids an internal API call to the Customer Service.
    """
    import jwt
    try:
        # Decode without verifying signature since it's already verified by DRF auth backend
        payload = jwt.decode(access_token_str, options={"verify_signature": False})
        branch = payload.get("branch_name") or payload.get("branch_code")
        return branch
    except Exception as e:
        print(f"fetch_user_branch error decoding token: {e}")
    return None


def fetch_customer_id_by_code(user_code):
    """
    Call the Customer Service to resolve a user_code (e.g. 'CUST001')
    into the customer's primary ID (integer).

    Endpoint (add to customer project):
        GET /api/customer/customers/by-code/<user_code>/

    Returns:
        str  - the customer ID (as stored in GoldLoan.customer_id)
        None - if not found or service unreachable
    """
    try:
        url = f"{settings.CUSTOMER_SERVICE_URL}/api/customer/customers/by-code/{user_code}/"
        response = requests.get(
            url,
            headers={"X-SERVICE-KEY": settings.CUSTOMER_SERVICE_API_KEY},
            timeout=5,
        )
        if response.ok:
            data = response.json()
            # Expected response: {"customer_id": "42", "user_code": "CUST001"}
            customer_id = data.get("customer_id")
            if customer_id is not None:
                return str(customer_id)
    except requests.RequestException as e:
        print(f"Customer service error (by-code lookup): {e}", flush=True)

    return None



def get_user_permissions(access_token_str, user_id):
    """
    Check if user has 'checker' permission.
    Strategy:
    1. Decode JWT directly (fastest, no network call)
    2. Fall back to Customer Service API /requested/user/role/ (Bearer token)
    3. Fall back to /user/check/<user_id> (AllowAny) if token is rejected
    """
    import jwt as pyjwt

    # ── Step 1: Try to read permissions from JWT token directly ──────────
    try:
        payload = pyjwt.decode(access_token_str, options={"verify_signature": False})
        jwt_permissions = (
            payload.get("permissions") or
            payload.get("permission") or
            payload.get("roles") or
            payload.get("role") or
            []
        )
        if isinstance(jwt_permissions, str):
            jwt_permissions = [jwt_permissions]

        if jwt_permissions:
            return "checker" in [p.lower() for p in jwt_permissions]
    except Exception:
        pass

    # ── Step 2: Customer Service API (Bearer token) ───────────────────────
    try:
        url = f"{settings.CUSTOMER_SERVICE_URL}/api/customer/requested/user/role/"
        response = requests.get(
            url,
            headers={"Authorization": f"Bearer {access_token_str}"},
            timeout=5,
        )
        if response.ok:
            data = response.json()
            if data.get("status") != "failed":
                permissions = data.get("data", {}).get("permission", [])
                return "checker" in [p.lower() for p in permissions]

        # ── Step 3: Fallback by user_id (AllowAny — no auth needed) ──────
        if user_id:
            # UserProfileCheckAPIView: GET /user/check/<pk>  (no trailing slash)
            fallback_url = f"{settings.CUSTOMER_SERVICE_URL}/api/customer/user/check/{user_id}"
            fallback_response = requests.get(fallback_url, timeout=5)
            if fallback_response.ok:
                data = fallback_response.json()
                permissions = data.get("permissions") or []
                return "checker" in [p.lower() for p in permissions]

        return False

    except requests.Timeout:
        return False
    except requests.RequestException:
        return False

# def get_user_permissions(token):
#     try:
#         url = f"{settings.CUSTOMER_SERVICE_URL}/api/customer/requested/user/role/"
#         response = requests.get(
#             url,
#             headers={
#                 "Authorization": f"Bearer {token}",
#             },
#             timeout=5
#         )
#         user_id = token.get("user_id")  # Extract user_id from token for later use
#         if response.ok:
#             data = response.json()
#             # print("User Permissions from API:", data)  # Debugging line to check API response
#              # Debugging line to check Checker permission
#             # list_permissions = data.get("data", {}).get("permission", [])
#             return True if "Checker" in data.get("data", {}).get("permission",[]) else False
#         if response.status_code == 401 and user_id:
#             print("Token expired, falling back to user_id lookup...")
#             fallback_url = f"{settings.CUSTOMER_SERVICE_URL}/api/customer/user/check/{user_id}"
#             fallback_response = requests.get(
#                 fallback_url,  # ← no Authorization header
#                 timeout=5
#             )

#             if fallback_response.ok:
#                 data = fallback_response.json()
#                 permissions = data.get("data", {}).get("permissions", [])
#                 return "Checker" in permissions if permissions else False

        
#     except requests.RequestException as e:
#         print("Error fetching user permissions:", e)
#     return False