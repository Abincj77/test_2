"""
URL configuration for goldloan project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from rest_framework import permissions
from drf_yasg.views import get_schema_view
from drf_yasg import openapi

from django.conf import settings

schema_url = settings.SWAGGER_SETTINGS.get('DEFAULT_API_URL', None) if hasattr(settings, 'SWAGGER_SETTINGS') else None

schema_view = get_schema_view(
   openapi.Info(
      title="MRG Gold module API",
      default_version='v1',
      description="API documentation for the MRG Gold module project",
      terms_of_service="https://www.google.com/policies/terms/",
      contact=openapi.Contact(email="contact@mrg.local"),
      license=openapi.License(name="BSD License"),
   ),
   url=schema_url, 
   public=True,
   permission_classes=(permissions.AllowAny,),
)

urlpatterns = [
    path('swagger/', schema_view.with_ui('swagger', cache_timeout=0), name='schema-swagger-ui'),
    path('redoc/', schema_view.with_ui('redoc', cache_timeout=0), name='schema-redoc'),
    path('admin/', admin.site.urls),
    path('api/goldloan/', include('goldloanapp.urls')),
    path('api/admin/',    include('adminapp.urls')),
]
