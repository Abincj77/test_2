from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework.permissions import AllowAny
from rest_framework_simplejwt.authentication import JWTAuthentication


class CustomJWTAuthentication(JWTAuthentication):

    def get_user(self, validated_token):
        """
        Microservice support: If the user doesn't exist in the local database,
        return a mock user object instead of failing with 401.
        """
        try:
            user = super().get_user(validated_token)
            if user:
                return user
        except AuthenticationFailed:
            pass

        # If user record is missing locally, return a StatelessUser object
        from django.contrib.auth.models import AnonymousUser
        
        class StatelessUser(AnonymousUser):
            def __init__(self, token_data):
                super().__init__()
                self.token_data = token_data
                self.id = token_data.get("user_id") or token_data.get("id")
                self.pk = self.id
                self.username = f"user_{self.id}"
                
            def __str__(self):
                return f"StatelessUser (ID: {self.id})"
            
            @property
            def is_authenticated(self):
                return True

            @property
            def is_anonymous(self):
                return False

            @property
            def is_active(self):
                return True

            @property
            def is_staff(self):
                # Optionally pass 'is_staff' in JWT claims to use it here
                return self.token_data.get("is_staff", False)

        return StatelessUser(validated_token)

    def authenticate(self, request):
        """
        Custom JWT authentication that:
        - Allows public APIs (with `AllowAny` permission) to proceed without a token.
        - Returns a custom error message if the token is invalid or expired.
        """
        # Check if the view allows public access
        if request.resolver_match is not None:
            view = request.resolver_match.func.view_class
            if hasattr(view, "permission_classes") and AllowAny in view.permission_classes:
                return None 
            
        # Get Authorization header
        header = self.get_header(request)
        error_response = {"status":"failed","response_code":status.HTTP_401_UNAUTHORIZED,"message":"Sorry, Authentication credentials not provided"}

        # If the token is missing in a private API, return a custom response
        if header is None:
            raise AuthenticationFailed(error_response)
        raw_token = self.get_raw_token(header)

        # If the token is not found, return a custom error
        if raw_token is None:
            raise AuthenticationFailed(error_response)
        
        error_response = {"status":"failed","response_code":status.HTTP_401_UNAUTHORIZED,"message":"Sorry, Invalid authentication credentials provided"}
        try:
            validated_token = self.get_validated_token(raw_token)
        except (InvalidToken, TokenError):
            raise AuthenticationFailed(error_response)
        
        return self.get_user(validated_token), validated_token
    



    
    