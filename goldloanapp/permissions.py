from rest_framework.permissions import BasePermission
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed


class IsSuperAdmin(BasePermission):
    
    def has_permission(self, request, view):
        try:
            if request.user and request.user.is_authenticated and request.user.user_role == "super_admin":
                return True
            raise AuthenticationFailed({"status":"failed","response_code":status.HTTP_500_INTERNAL_SERVER_ERROR,"message":"Sorry, Invalid authentication credentials provided"})
        except:
            raise AuthenticationFailed({"status":"failed","response_code":status.HTTP_500_INTERNAL_SERVER_ERROR,"message":"Sorry, Invalid authentication credentials provided"})

